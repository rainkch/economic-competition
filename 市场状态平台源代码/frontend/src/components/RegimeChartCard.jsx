import React, { useEffect, useRef } from "react";

export default function RegimeChartCard({ history, model }) {
  const chartRef = useRef(null);

  useEffect(() => {
    const ec = window.echarts;
    if (!ec || !chartRef.current || !Array.isArray(history) || history.length === 0) return;
    const inst = ec.init(chartRef.current);
    const tail = history.slice(-500);
    const dates = tail.map((d) => d.trade_date);
    const labels =
      model === "2x2"
        ? ["复苏 (R0)", "过热 (R1)", "滞胀 (R2)", "衰退 (R3)"]
        : ["Risk-On 扩张", "震荡轮动", "通胀/紧缩", "Risk-Off 避险"];
    const colors = ["#10b981", "#f59e0b", "#ef4444", "#3b82f6"];

    inst.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: labels, textStyle: { color: "#cbd5e1", fontSize: 11 }, top: 0 },
      grid: { left: 42, right: 18, top: 32, bottom: 26 },
      xAxis: {
        type: "category",
        data: dates,
        axisLabel: { color: "#94a3b8", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 1,
        axisLabel: { color: "#94a3b8", fontSize: 11 },
        splitLine: { lineStyle: { color: "#1e293b" } },
      },
      series: [0, 1, 2, 3].map((k) => ({
        name: labels[k],
        type: "line",
        stack: "prob",
        areaStyle: { opacity: 0.45 },
        showSymbol: false,
        lineStyle: { width: 1.2, color: colors[k] },
        itemStyle: { color: colors[k] },
        data: tail.map((r) => Number((r[`prob_r${k}`] ?? 0).toFixed(3))),
      })),
    });

    const onResize = () => inst.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      inst.dispose();
    };
  }, [history, model]);

  return (
    <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
      <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 8, color: "#f1f5f9" }}>
        近 500 交易日市场状态证据/后验概率堆叠图（React + ECharts 5 组件渲染 · 模型：{model.toUpperCase()}）
      </div>
      <div ref={chartRef} style={{ width: "100%", height: 240 }} />
    </div>
  );
}

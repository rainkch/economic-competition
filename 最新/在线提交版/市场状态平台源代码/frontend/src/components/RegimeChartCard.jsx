import React, { useEffect, useRef } from "react";

export default function RegimeChartCard({ history, model, theme = "dark" }) {
  const chartRef = useRef(null);
  const isLight = theme === "light";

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
    const axisColor = isLight ? "#475569" : "#94a3b8";
    const splitColor = isLight ? "#e2e8f0" : "#1e293b";

    inst.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: labels, textStyle: { color: isLight ? "#1e293b" : "#cbd5e1", fontSize: 11 }, top: 0 },
      grid: { left: 42, right: 18, top: 32, bottom: 26 },
      xAxis: {
        type: "category",
        data: dates,
        axisLabel: { color: axisColor, fontSize: 11 },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 1,
        axisLabel: { color: axisColor, fontSize: 11 },
        splitLine: { lineStyle: { color: splitColor } },
      },
      series: [0, 1, 2, 3].map((k) => ({
        name: labels[k],
        type: "line",
        stack: "prob",
        areaStyle: { opacity: isLight ? 0.35 : 0.45 },
        showSymbol: false,
        lineStyle: { width: 1.2, color: colors[k] },
        itemStyle: { color: colors[k] },
        data: tail.map((r) => Number((r[`prob_r${k}`] ?? 0).toFixed(3))),
      })),
    });

    const onResize = () => inst.resize();
    window.addEventListener("resize", onResize);
    let ro = null;
    if (typeof ResizeObserver !== "undefined" && chartRef.current) {
      ro = new ResizeObserver(() => inst.resize());
      ro.observe(chartRef.current);
    }
    return () => {
      window.removeEventListener("resize", onResize);
      if (ro) ro.disconnect();
      inst.dispose();
    };
  }, [history, model, isLight]);

  return (
    <div
      style={{
        background: isLight ? "#ffffff" : "#0f172a",
        border: `1px solid ${isLight ? "#e2e8f0" : "#1e293b"}`,
        borderRadius: 10,
        padding: 16,
      }}
    >
      <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 8, color: isLight ? "#0f172a" : "#f1f5f9" }}>
        近 {Math.min(history?.length || 0, 500)} 个项目日 · {model === "2x2" ? "宏观象限证据分布" : "GMM 后验概率分布"}
      </div>
      <div ref={chartRef} style={{ width: "100%", height: 240 }} />
    </div>
  );
}

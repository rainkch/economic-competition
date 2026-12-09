import React from "react";

export default function TopControlBar({
  activeView,
  setActiveView,
  model,
  setModel,
  regime,
  wsStatus,
  lastTick,
  permInfo,
  authUser,
  onLoginClick,
  onLogout,
}) {
  const roleLabel = permInfo?.effective_permissions?.label || "公开访客 (Viewer)";
  const roleKey = permInfo?.effective_role || "viewer";
  const badgeColors = {
    viewer: { bg: "rgba(148,163,184,0.16)", fg: "#cbd5e1", border: "#475569" },
    analyst: { bg: "rgba(59,130,246,0.18)", fg: "#93c5fd", border: "#2563eb" },
    admin: { bg: "rgba(16,185,129,0.18)", fg: "#6ee7b7", border: "#059669" },
  };
  const bc = badgeColors[roleKey] || badgeColors.viewer;

  return (
    <header
      style={{
        height: 48,
        background: "#0b1120",
        borderBottom: "1px solid #1e293b",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        padding: "0 16px",
        color: "#e2e8f0",
        fontFamily: "system-ui, -apple-system, sans-serif",
        fontSize: 13,
        flexShrink: 0,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <span style={{ fontWeight: 700, fontSize: 14, color: "#f8fafc", letterSpacing: 0.3 }}>
          国元·上科大 市场状态智能监控平台
        </span>
        <div style={{ display: "flex", background: "#1e293b", borderRadius: 6, padding: 2, gap: 2 }}>
          <button
            type="button"
            onClick={() => setActiveView("workspace")}
            style={{
              border: "none",
              borderRadius: 5,
              padding: "4px 10px",
              fontSize: 12,
              cursor: "pointer",
              fontWeight: 600,
              background: activeView === "workspace" ? "#2563eb" : "transparent",
              color: activeView === "workspace" ? "#ffffff" : "#94a3b8",
            }}
          >
            六大投研业务工作台
          </button>
          <button
            type="button"
            onClick={() => setActiveView("inspector")}
            style={{
              border: "none",
              borderRadius: 5,
              padding: "4px 10px",
              fontSize: 12,
              cursor: "pointer",
              fontWeight: 600,
              background: activeView === "inspector" ? "#2563eb" : "transparent",
              color: activeView === "inspector" ? "#ffffff" : "#94a3b8",
            }}
          >
            React 分布式治理·权限·GraphQL 中心
          </button>
        </div>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        {regime && (
          <span style={{ color: "#94a3b8", fontSize: 12 }}>
            当前状态 ({regime.trade_date})：
            <b style={{ color: regime.meta?.color || "#38bdf8", marginLeft: 4 }}>
              {regime.regime_label}
            </b>
          </span>
        )}

        <select
          aria-label="切换状态识别模型"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          style={{
            background: "#1e293b",
            color: "#e2e8f0",
            border: "1px solid #334155",
            borderRadius: 6,
            padding: "3px 8px",
            fontSize: 12,
          }}
        >
          <option value="2x2">主模型：2×2 增长×通胀四象限</option>
          <option value="gmm">对照模型：跨资产因果 GMM</option>
        </select>

        <span
          title={lastTick ? `最新实时流事件: ${lastTick.asset_code} @ ${lastTick.value}` : "WebSocket 实时通道"}
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 5,
            fontSize: 12,
            color: wsStatus === "CONNECTED" ? "#34d399" : "#94a3b8",
          }}
        >
          <span
            style={{
              width: 7,
              height: 7,
              borderRadius: "50%",
              background: wsStatus === "CONNECTED" ? "#10b981" : "#64748b",
            }}
          />
          WS {wsStatus === "CONNECTED" ? "实时在线" : "重连中"}
          {lastTick?.e2e_push_ms != null ? ` (${lastTick.e2e_push_ms}ms)` : ""}
        </span>

        <span
          style={{
            background: bc.bg,
            color: bc.fg,
            border: `1px solid ${bc.border}`,
            borderRadius: 999,
            padding: "2px 10px",
            fontSize: 11,
            fontWeight: 600,
          }}
        >
          数据权限：{roleLabel}
        </span>

        {authUser ? (
          <button
            type="button"
            onClick={onLogout}
            style={{
              background: "#1e293b",
              color: "#cbd5e1",
              border: "1px solid #334155",
              borderRadius: 6,
              padding: "3px 9px",
              fontSize: 12,
              cursor: "pointer",
            }}
          >
            退出 ({authUser.username})
          </button>
        ) : (
          <button
            type="button"
            onClick={onLoginClick}
            style={{
              background: "#0f766e",
              color: "#ffffff",
              border: "none",
              borderRadius: 6,
              padding: "4px 10px",
              fontSize: 12,
              cursor: "pointer",
              fontWeight: 600,
            }}
          >
            JWT 角色登录
          </button>
        )}
      </div>
    </header>
  );
}

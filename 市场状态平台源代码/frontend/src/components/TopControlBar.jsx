import React from "react";

export default function TopControlBar({
  activeView,
  setActiveView,
  model,
  setModel,
  theme,
  onToggleTheme,
  onOpenCmdK,
  onOpenTimeMachine,
  onOpenDailyBrief,
  regime,
  wsStatus,
  lastTick,
  permInfo,
  authUser,
  onLoginClick,
  onLogout,
}) {
  const isLight = theme === "light";
  const roleKey = permInfo?.effective_role || "viewer";
  const wsOnline = wsStatus === "CONNECTED";

  // Unified neutral pill control style (30px height) for clean visual rhythm
  const pillCtrlStyle = {
    height: 30,
    display: "inline-flex",
    alignItems: "center",
    gap: 5,
    background: isLight ? "#f5f5f7" : "#151f32",
    color: isLight ? "#1d1d1f" : "#e2e8f0",
    border: `1px solid ${isLight ? "rgba(0,0,0,0.10)" : "#293548"}`,
    borderRadius: 999,
    padding: "0 11px",
    fontSize: 12,
    fontWeight: 500,
    cursor: "pointer",
    whiteSpace: "nowrap",
    transition: "background 0.15s ease, border-color 0.15s ease",
  };

  const wsTitle = wsOnline
    ? `WebSocket 实时通道在线${lastTick ? ` · 最新 ${lastTick.asset_code} @ ${lastTick.value} (${lastTick.compute_ms ?? "--"}ms)` : ""}`
    : "WebSocket 重连中...";

  return (
    <header
      className="top-bar"
      style={{
        background: isLight ? "rgba(255,255,255,0.92)" : "rgba(11,17,32,0.94)",
        borderBottom: `1px solid ${isLight ? "rgba(0,0,0,0.07)" : "#1e293b"}`,
        color: isLight ? "#1d1d1f" : "#e2e8f0",
        fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'Microsoft YaHei', sans-serif",
        fontSize: 12.5,
      }}
    >
      {/* Left Zone: Brand + Live Status Dot + Primary View Switcher */}
      <div className="top-bar-left">
        <div style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
          <div
            style={{
              width: 26,
              height: 26,
              borderRadius: 8,
              background: isLight
                ? "linear-gradient(135deg, #1d1d1f 0%, #424245 100%)"
                : "linear-gradient(135deg, #2563eb, #06b6d4)",
              color: "#fff",
              fontWeight: 800,
              fontSize: 11.5,
              display: "grid",
              placeItems: "center",
              flexShrink: 0,
            }}
          >
            GY
          </div>
          <span
            className="brand-title-full"
            style={{ fontWeight: 700, fontSize: 13.5, color: isLight ? "#1d1d1f" : "#f8fafc", whiteSpace: "nowrap", letterSpacing: "-0.01em" }}
          >
            国元·上科大 市场状态监控平台
          </span>
          <span
            className="brand-title-short"
            style={{ fontWeight: 700, fontSize: 13, color: isLight ? "#1d1d1f" : "#f8fafc", whiteSpace: "nowrap" }}
          >
            国元·市场状态平台
          </span>
          <span
            title={wsTitle}
            style={{
              width: 7,
              height: 7,
              borderRadius: "50%",
              background: wsOnline ? "#10b981" : "#94a3b8",
              boxShadow: wsOnline ? "0 0 6px rgba(16,185,129,0.55)" : "none",
              flexShrink: 0,
              cursor: "help",
            }}
          />
        </div>

        <div
          className="top-view-pill"
          style={{
            background: isLight ? "rgba(229,229,234,0.76)" : "#162033",
            border: `1px solid ${isLight ? "rgba(0,0,0,0.05)" : "rgba(56,189,248,0.16)"}`,
          }}
        >
          <button
            type="button"
            onClick={() => setActiveView("workspace")}
            style={{
              background: activeView === "workspace" ? (isLight ? "#ffffff" : "#2563eb") : "transparent",
              color:
                activeView === "workspace"
                  ? isLight
                    ? "#1d1d1f"
                    : "#ffffff"
                  : isLight
                  ? "#6e6e73"
                  : "#94a3b8",
              boxShadow: activeView === "workspace" && isLight ? "0 1px 4px rgba(0,0,0,0.09)" : "none",
            }}
          >
            投研工作台
          </button>
          <button
            type="button"
            onClick={() => setActiveView("inspector")}
            title="微服务健康探针、RBAC 权限矩阵、OpenAPI 与 GraphQL 接口中心"
            style={{
              background: activeView === "inspector" ? (isLight ? "#ffffff" : "#2563eb") : "transparent",
              color:
                activeView === "inspector"
                  ? isLight
                    ? "#1d1d1f"
                    : "#ffffff"
                  : isLight
                  ? "#6e6e73"
                  : "#94a3b8",
              boxShadow: activeView === "inspector" && isLight ? "0 1px 4px rgba(0,0,0,0.09)" : "none",
            }}
          >
            架构与接口
          </button>
        </div>
      </div>

      {/* Right Zone: Cohesive Equal-Height Action Bar (Zero duplicate buttons) */}
      <div className="top-bar-right">
        <select
          aria-label="切换状态识别模型"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          style={{
            ...pillCtrlStyle,
            fontWeight: 600,
            padding: "0 10px",
          }}
        >
          <option value="2x2">2×2 增长×通胀</option>
          <option value="gmm">跨资产因果 GMM</option>
        </select>

        <button
          type="button"
          onClick={() => onOpenTimeMachine(regime?.trade_date)}
          title={`历史状态时光机 · 样本期末 ${regime?.trade_date || "--"}（点击回溯 2005–2026 任意交易日切面）`}
          style={pillCtrlStyle}
        >
          <span>🕰</span>
          <span className="hide-narrow-xl" style={{ color: isLight ? "#6e6e73" : "#94a3b8" }}>
            时光机
          </span>
          {regime?.regime_label && (
            <b style={{ color: regime.meta?.color || (isLight ? "#0071e3" : "#38bdf8"), fontWeight: 700 }}>
              {regime.regime_label}
            </b>
          )}
        </button>

        <button
          type="button"
          onClick={onOpenDailyBrief}
          title="打开市场状态投研晨报（富排版预览 · 支持打印 / 导出 PDF）"
          style={pillCtrlStyle}
        >
          <span>📄 晨报</span>
        </button>

        <button
          type="button"
          onClick={onOpenCmdK}
          title="全局搜索资产、22维特征、衍生表与历史危机锚点 (Ctrl+K)"
          style={pillCtrlStyle}
        >
          <span>🔍 快搜</span>
          <kbd
            className="hide-narrow-xl"
            style={{
              fontSize: 10,
              padding: "1px 5px",
              borderRadius: 4,
              background: isLight ? "rgba(0,0,0,0.06)" : "#1e293b",
              color: isLight ? "#6e6e73" : "#94a3b8",
              fontFamily: "ui-monospace, monospace",
            }}
          >
            ⌘K
          </kbd>
        </button>

        <button
          type="button"
          onClick={onToggleTheme}
          title={isLight ? "切换为深色终端主题" : "切换为浅色投研主题"}
          aria-label="切换主题"
          style={{
            ...pillCtrlStyle,
            width: 30,
            padding: 0,
            justifyContent: "center",
          }}
        >
          {isLight ? "🌙" : "☀️"}
        </button>

        {authUser ? (
          <button
            type="button"
            onClick={onLogout}
            title={`当前已认证角色：${roleKey.toUpperCase()}（点击退出登录）`}
            style={{
              ...pillCtrlStyle,
              background: isLight ? "rgba(16,185,129,0.12)" : "rgba(16,185,129,0.18)",
              borderColor: isLight ? "rgba(16,185,129,0.35)" : "#059669",
              color: isLight ? "#15803d" : "#6ee7b7",
              fontWeight: 600,
            }}
          >
            <span>● {authUser.username}</span>
            <span style={{ opacity: 0.75, fontSize: 11 }}>退出</span>
          </button>
        ) : (
          <button
            type="button"
            onClick={onLoginClick}
            title="当前为公开访客只读模式，点击登录 analyst / admin 解锁写操作与隔离样本原值"
            style={{
              ...pillCtrlStyle,
              background: isLight ? "#1d1d1f" : "#2563eb",
              borderColor: isLight ? "#1d1d1f" : "#2563eb",
              color: "#ffffff",
              fontWeight: 600,
            }}
          >
            <span>登录</span>
          </button>
        )}
      </div>
    </header>
  );
}

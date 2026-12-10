import React, { useEffect, useState } from "react";

const MODEL_OPTIONS = [
  {
    value: "2x2",
    label: "2×2 增长×通胀",
    tag: "宏观锚",
    dot: "#10b981",
    desc: "发布日对齐中美四象限 · 低换手战略配置",
  },
  {
    value: "gmm",
    label: "跨资产因果 GMM",
    tag: "快风控",
    dot: "#0071e3",
    desc: "22维多资产统计聚类 · 尾部波动灵敏避险",
  },
];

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
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const currentModelOpt = MODEL_OPTIONS.find((m) => m.value === model) || MODEL_OPTIONS[0];

  useEffect(() => {
    if (!modelMenuOpen) return;
    const closeOnEscOrBlur = (e) => {
      if (!e || e.type === "blur" || e.key === "Escape") {
        setModelMenuOpen(false);
      }
    };
    window.addEventListener("keydown", closeOnEscOrBlur);
    window.addEventListener("blur", closeOnEscOrBlur);
    return () => {
      window.removeEventListener("keydown", closeOnEscOrBlur);
      window.removeEventListener("blur", closeOnEscOrBlur);
    };
  }, [modelMenuOpen]);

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
        <div className="model-dd-wrap">
          <button
            type="button"
            aria-label="切换状态识别模型"
            aria-haspopup="listbox"
            aria-expanded={modelMenuOpen}
            onClick={() => setModelMenuOpen((v) => !v)}
            style={{
              ...pillCtrlStyle,
              fontWeight: 600,
              padding: "0 11px",
              gap: 6,
              borderColor: modelMenuOpen
                ? isLight
                  ? "#0071e3"
                  : "#38bdf8"
                : isLight
                ? "rgba(0,0,0,0.10)"
                : "#293548",
              boxShadow: modelMenuOpen
                ? isLight
                  ? "0 0 0 3px rgba(0,113,227,0.15)"
                  : "0 0 0 3px rgba(56,189,248,0.18)"
                : "none",
              background: modelMenuOpen
                ? isLight
                  ? "#ffffff"
                  : "#1b2840"
                : pillCtrlStyle.background,
            }}
          >
            <span
              style={{
                width: 6.5,
                height: 6.5,
                borderRadius: "50%",
                background: currentModelOpt.dot,
                flexShrink: 0,
              }}
            />
            <span>{currentModelOpt.label}</span>
            <svg
              width="11"
              height="11"
              viewBox="0 0 12 12"
              fill="none"
              style={{
                opacity: 0.65,
                transform: modelMenuOpen ? "rotate(180deg)" : "rotate(0deg)",
                transition: "transform 0.18s ease",
                flexShrink: 0,
              }}
            >
              <path
                d="M2.5 4.5L6 8L9.5 4.5"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>

          {modelMenuOpen && (
            <>
              <div className="model-dd-backdrop" onClick={() => setModelMenuOpen(false)} />
              <div
                className="model-dd-menu"
                role="listbox"
                aria-label="市场状态识别模型列表"
                style={{
                  background: isLight ? "rgba(255,255,255,0.96)" : "rgba(15,23,42,0.96)",
                  border: `1px solid ${isLight ? "rgba(0,0,0,0.09)" : "rgba(56,189,248,0.28)"}`,
                  boxShadow: isLight
                    ? "0 16px 40px rgba(0,0,0,0.14), 0 2px 8px rgba(0,0,0,0.05)"
                    : "0 18px 44px rgba(0,0,0,0.55)",
                }}
              >
                {MODEL_OPTIONS.map((opt) => {
                  const active = opt.value === model;
                  const accentCol = isLight ? "#0071e3" : "#38bdf8";
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`model-dd-opt ${isLight ? "model-dd-opt--light" : "model-dd-opt--dark"}${active ? " is-active" : ""}`}
                      onClick={() => {
                        setModelMenuOpen(false);
                        if (opt.value !== model) setModel(opt.value);
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <span
                            style={{
                              width: 6.5,
                              height: 6.5,
                              borderRadius: "50%",
                              background: opt.dot,
                              flexShrink: 0,
                            }}
                          />
                          <span
                            style={{
                              fontSize: 12.5,
                              fontWeight: 650,
                              color: active ? accentCol : isLight ? "#1d1d1f" : "#f8fafc",
                            }}
                          >
                            {opt.label}
                          </span>
                          <span
                            style={{
                              fontSize: 10.5,
                              padding: "1px 6px",
                              borderRadius: 999,
                              background: isLight ? "rgba(0,0,0,0.055)" : "rgba(148,163,184,0.16)",
                              color: isLight ? "#6e6e73" : "#cbd5e1",
                              fontWeight: 600,
                            }}
                          >
                            {opt.tag}
                          </span>
                        </div>
                        <div
                          style={{
                            fontSize: 11,
                            color: isLight ? "#6e6e73" : "#94a3b8",
                            marginTop: 3,
                            paddingLeft: 12.5,
                            lineHeight: 1.35,
                          }}
                        >
                          {opt.desc}
                        </div>
                      </div>
                      <span
                        style={{
                          color: accentCol,
                          fontWeight: 700,
                          fontSize: 13,
                          opacity: active ? 1 : 0,
                          marginTop: 1,
                          flexShrink: 0,
                        }}
                      >
                        ✓
                      </span>
                    </button>
                  );
                })}
              </div>
            </>
          )}
        </div>

        <button
          type="button"
          onClick={() => onOpenTimeMachine(regime?.trade_date)}
          title={`历史截面还原 · 样本期末 ${regime?.trade_date || "--"}（点击回溯 2005–2026 任意交易日五类数据切面）`}
          style={pillCtrlStyle}
        >
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" style={{ opacity: 0.72, flexShrink: 0 }}>
            <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.4" />
            <path d="M8 4.8V8L10.3 9.4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>历史截面还原</span>
        </button>

        <button
          type="button"
          onClick={onOpenDailyBrief}
          title="打开市场状态投研晨报（富排版预览 · 支持打印 / 导出 PDF）"
          style={pillCtrlStyle}
        >
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" style={{ opacity: 0.72, flexShrink: 0 }}>
            <path d="M4 2.5h5.5L12.5 5.5v8a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1Z" stroke="currentColor" strokeWidth="1.35" strokeLinejoin="round" />
            <path d="M5.5 8h5M5.5 10.6h3.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
          </svg>
          <span>投研晨报</span>
        </button>

        <button
          type="button"
          onClick={onOpenCmdK}
          title="全局搜索资产、22维特征、衍生表与历史危机锚点 (Ctrl+K)"
          style={pillCtrlStyle}
        >
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" style={{ opacity: 0.72, flexShrink: 0 }}>
            <circle cx="7.2" cy="7.2" r="4.8" stroke="currentColor" strokeWidth="1.4" />
            <path d="M11 11l2.8 2.8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
          <span>检索</span>
          <kbd
            className="hide-narrow-xl"
            style={{
              fontSize: 10,
              padding: "1px 5px",
              borderRadius: 4,
              background: isLight ? "rgba(0,0,0,0.06)" : "#1e293b",
              color: isLight ? "#64748b" : "#94a3b8",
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
          {isLight ? (
            <svg width="13.5" height="13.5" viewBox="0 0 16 16" fill="none">
              <path d="M12.6 9.8A5.2 5.2 0 1 1 6.2 3.4a4.2 4.2 0 0 0 6.4 6.4Z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
            </svg>
          ) : (
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
              <circle cx="8" cy="8" r="2.8" stroke="currentColor" strokeWidth="1.4" />
              <path d="M8 2v1.5M8 12.5V14M2 8h1.5M12.5 8H14M3.8 3.8l1.1 1.1M11.1 11.1l1.1 1.1M12.2 3.8l-1.1 1.1M4.9 11.1l-1.1 1.1" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
            </svg>
          )}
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

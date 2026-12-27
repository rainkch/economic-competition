import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import TopControlBar from "./components/TopControlBar";
import GovernanceInspector from "./components/GovernanceInspector";

const STATIC_COMMANDS = [
  { id: "tab-cockpit", kind: "模块导航", title: "1. 宏观与配置总览", sub: "市场脉搏条、宏观坐标与组合权重表、因子归因与净值对比", action: { type: "NAV_TAB", tab: "cockpit" } },
  { id: "tab-datahub", kind: "模块导航", title: "2. 全球资产与多源数据", sub: "跨资产比价、32衍生表、18.5万宏观日历、95万舆情检索、1000篇研报", action: { type: "NAV_TAB", tab: "datahub" } },
  { id: "tab-regime", kind: "模块导航", title: "3. 状态推演与组合沙盒", sub: "组合权重回测沙盒、黑天鹅压力推演、马尔可夫展望与 20 年周期复盘", action: { type: "NAV_TAB", tab: "regime" } },
  { id: "tab-features", kind: "模块导航", title: "4. 跨资产因子与相关性", sub: "情绪与资金流脉搏、条件相关性迁移、23维因子走势与归因", action: { type: "NAV_TAB", tab: "features" } },
  { id: "tab-alerts", kind: "模块导航", title: "5. 实时盘口与风险预警", sub: "A股实时盘口、危机回放、10万条压测、告警确认与飞书通知", action: { type: "NAV_TAB", tab: "alerts" } },
  { id: "tab-governance", kind: "模块导航", title: "6. 数据质量与血缘审计", sub: "五层血缘拓扑、SHA-256 指纹审计、按角色脱敏的隔离样本", action: { type: "NAV_TAB", tab: "governance" } },
  { id: "view-inspector", kind: "架构与接口", title: "架构与接口中心 (System · RBAC · OpenAPI · GraphQL)", sub: "微服务探针、五类数据时效性、RBAC权限矩阵、OpenAPI / GraphQL 在线调试", action: { type: "VIEW_INSPECTOR" } },
  { id: "cmd-brief", kind: "投研工具", title: "📄 生成今日市场状态投研晨报 (支持打印 / 导出 PDF)", sub: "自动汇总当前双模型判定、核心归因与跨资产配置建议", action: { type: "DAILY_BRIEF" } },
  { id: "tm-2008", kind: "历史截面", title: "历史截面还原：2008-10-15 雷曼破产全球金融危机", sub: "还原 2008 GFC 当日双模型判定、极端因子 Z 分、宏观日历与新闻", action: { type: "TIME_MACHINE", date: "2008-10-15" } },
  { id: "tm-2015", kind: "历史截面", title: "历史截面还原：2015-07-08 A股高杠杆流动性冲击", sub: "还原 2015 异常波动期间波动率因子与避险资产表现", action: { type: "TIME_MACHINE", date: "2015-07-08" } },
  { id: "tm-2020", kind: "历史截面", title: "历史截面还原：2020-03-16 新冠疫情全球熔断冲击", sub: "还原美股熔断当日股债金相关性、宏观预期差与舆情", action: { type: "TIME_MACHINE", date: "2020-03-16" } },
  { id: "tm-2022", kind: "历史截面", title: "历史截面还原：2022-06-15 美联储激进加息 75bp (样本外)", sub: "还原 2022 高通胀滞胀/紧缩周期股债双杀切面", action: { type: "TIME_MACHINE", date: "2022-06-15" } },
  { id: "tm-2024", kind: "历史截面", title: "历史截面还原：2024-09-26 全球降息周期与政策转向 (样本外)", sub: "还原 2024 秋季跨资产反弹与情绪修复切面", action: { type: "TIME_MACHINE", date: "2024-09-26" } },
];

// Keep the iframe URL stable during postMessage model switches. On remount, use the
// current React selection so returning from the inspector does not reset the model.
function WorkspaceFrame({ model, frameRef }) {
  const initialModel = useRef(model).current;
  return (
    <iframe
      ref={frameRef}
      className="app-workspace-frame"
      title="Market Regime Full Research Workspace"
      src={`/static/standalone.html?embed=1&v=20261227b&model=${encodeURIComponent(initialModel)}`}
    />
  );
}

export default function App() {
  const iframeRef = useRef(null);
  const cmdInputRef = useRef(null);
  const pendingPostRef = useRef(null);

  const [activeView, setActiveView] = useState("workspace");
  const [model, setModelState] = useState("2x2");
  const [theme, setThemeState] = useState(() => {
    try {
      return localStorage.getItem("platform_theme") === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });
  const [regime, setRegime] = useState(null);
  const [permInfo, setPermInfo] = useState(null);
  const [wsStatus, setWsStatus] = useState("CONNECTING");
  const [lastTick, setLastTick] = useState(null);
  const [token, setToken] = useState(() => localStorage.getItem("fintech_jwt") || localStorage.getItem("jwt_token") || "");
  const [authUser, setAuthUser] = useState(() => {
    try {
      const raw = localStorage.getItem("fintech_user");
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });

  const [showLoginModal, setShowLoginModal] = useState(false);
  const [loginUsername, setLoginUsername] = useState("admin");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginErr, setLoginErr] = useState("");

  // Ctrl+K global command palette state
  const [cmdOpen, setCmdOpen] = useState(false);
  const [cmdQuery, setCmdQuery] = useState("");
  const [cmdIdx, setCmdIdx] = useState(0);
  const [searchCatalog, setSearchCatalog] = useState([]);

  // Sync both localStorage keys on startup if one exists
  useEffect(() => {
    if (token) {
      localStorage.setItem("fintech_jwt", token);
      localStorage.setItem("jwt_token", token);
    }
  }, [token]);

  const postToWorkspace = useCallback((payload) => {
    const win = iframeRef.current?.contentWindow;
    if (win) {
      win.postMessage(payload, window.location.origin);
    } else {
      pendingPostRef.current = payload;
    }
  }, []);

  const setModel = useCallback(
    (nextModel) => {
      setModelState(nextModel);
      postToWorkspace({ type: "SET_MODEL", model: nextModel });
    },
    [postToWorkspace]
  );

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next = prev === "light" ? "dark" : "light";
      try {
        localStorage.setItem("platform_theme", next);
      } catch {}
      postToWorkspace({ type: "SET_THEME", theme: next });
      return next;
    });
  }, [postToWorkspace]);

  const refreshState = useCallback(async () => {
    const hdrs = token ? { Authorization: `Bearer ${token}` } : {};
    try {
      const [regRes, permRes] = await Promise.all([
        fetch(`/api/v1/regimes/current?model=${model}`),
        fetch("/api/v1/auth/permissions", { headers: hdrs }),
      ]);
      if (regRes.ok) setRegime(await regRes.json());
      if (permRes.ok) {
        const pData = await permRes.json();
        setPermInfo(pData);
        // Auto-clear expired/stale JWT so UI never shows a zombie logged-in state
        if (token && pData?.effective_role === "viewer") {
          localStorage.removeItem("fintech_jwt");
          localStorage.removeItem("jwt_token");
          localStorage.removeItem("fintech_user");
          setToken("");
          setAuthUser(null);
          postToWorkspace({ type: "AUTH_SYNC", token: "", user: null });
        }
      }
    } catch {
      // keep existing UI state on transient errors
    }
  }, [model, token]);

  useEffect(() => {
    refreshState();
  }, [refreshState]);

  // Preload lightweight catalog for Ctrl+K global search (39 assets + 22 features + 32 derived sheets)
  useEffect(() => {
    Promise.all([
      fetch("/api/v1/data/assets").then((r) => (r.ok ? r.json() : [])),
      fetch("/api/v1/features/registry").then((r) => (r.ok ? r.json() : [])),
      fetch("/api/v1/data/derived/sheets").then((r) => (r.ok ? r.json() : [])),
    ])
      .then(([assets, feats, sheets]) => {
        const items = [];
        (assets || []).forEach((a) => {
          items.push({
            id: `asset-${a.asset_code}`,
            kind: "目标资产",
            title: `${a.asset_name} (${a.asset_code})`,
            sub: `${a.asset_class} · ${a.field_type} · ${a.start_date || ""}~${a.end_date || ""} (${a.record_count}条)`,
            action: { type: "OPEN_ASSET", asset_code: a.asset_code, asset_class: a.asset_class },
          });
        });
        (feats || []).forEach((f) => {
          items.push({
            id: `feat-${f.feature_code}`,
            kind: "23维特征",
            title: `${f.feature_name} [${f.feature_code}]`,
            sub: `分组: ${f.feature_group} · 公式: ${f.formula_desc} · 重要性 ${(Number(f.importance_score || 0) * 100).toFixed(2)}%`,
            action: { type: "OPEN_FEATURE", feature_code: f.feature_code },
          });
        });
        (sheets || []).forEach((s) => {
          items.push({
            id: `drv-${s.sheet_name}-${s.series_name}`,
            kind: "衍生指标",
            title: `${s.sheet_name} · ${s.series_name}`,
            sub: `${s.rows_count} 行 · ${s.start_date}~${s.end_date}`,
            action: { type: "OPEN_DERIVED", key: `${s.sheet_name}|${s.series_name}` },
          });
        });
        setSearchCatalog(items);
      })
      .catch(() => {});
  }, []);

  // Listen to messages from embedded standalone.html (single WebSocket source, login request, model/theme sync, Ctrl+K)
  useEffect(() => {
    const onMessage = (ev) => {
      if (ev.origin !== window.location.origin || ev.source !== iframeRef.current?.contentWindow) return;
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "OPEN_LOGIN") {
        setShowLoginModal(true);
      } else if (msg.type === "OPEN_CMD_K") {
        setCmdOpen(true);
        setCmdQuery("");
        setCmdIdx(0);
      } else if (msg.type === "MODEL_CHANGED" && (msg.model === "2x2" || msg.model === "gmm")) {
        setModelState(msg.model);
      } else if (msg.type === "THEME_CHANGED" && (msg.theme === "light" || msg.theme === "dark")) {
        setThemeState(msg.theme);
      } else if (msg.type === "WS_STATUS") {
        setWsStatus(msg.status);
      } else if (msg.type === "WS_TICK") {
        setWsStatus("CONNECTED");
        setLastTick(msg.tick);
      } else if (msg.type === "WORKSPACE_READY") {
        postToWorkspace({ type: "AUTH_SYNC", token, user: authUser });
        postToWorkspace({ type: "SET_THEME", theme });
        if (pendingPostRef.current) {
          const p = pendingPostRef.current;
          pendingPostRef.current = null;
          setTimeout(() => postToWorkspace(p), 120);
        }
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [authUser, postToWorkspace, theme, token]);

  // Fallback WS only when user switches to GovernanceInspector (iframe unmounted)
  useEffect(() => {
    if (activeView === "workspace") return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/realtime`);
    ws.onopen = () => setWsStatus("CONNECTED");
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "stream_tick") setLastTick(msg);
      } catch {}
    };
    ws.onclose = () => setWsStatus("DISCONNECTED");
    return () => ws.close();
  }, [activeView]);

  // Global Ctrl+K / Cmd+K shortcut
  useEffect(() => {
    const onKeyDown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
        setCmdQuery("");
        setCmdIdx(0);
      } else if (e.key === "Escape") {
        setCmdOpen(false);
        setShowLoginModal(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (cmdOpen) {
      setTimeout(() => cmdInputRef.current?.focus(), 30);
    }
  }, [cmdOpen]);

  const filteredCommands = useMemo(() => {
    const all = [...STATIC_COMMANDS, ...searchCatalog];
    const q = cmdQuery.trim().toLowerCase();
    if (!q) return all.slice(0, 18);
    return all
      .filter((item) => `${item.kind} ${item.title} ${item.sub}`.toLowerCase().includes(q))
      .slice(0, 24);
  }, [cmdQuery, searchCatalog]);

  const executeCommand = useCallback(
    (item) => {
      if (!item) return;
      setCmdOpen(false);
      const act = item.action;
      if (act.type === "VIEW_INSPECTOR") {
        setActiveView("inspector");
        return;
      }
      if (activeView !== "workspace") {
        pendingPostRef.current = { type: "CMD_EXEC", action: act };
        setActiveView("workspace");
      } else {
        postToWorkspace({ type: "CMD_EXEC", action: act });
      }
    },
    [activeView, postToWorkspace]
  );

  const openDailyBrief = useCallback(() => {
    const payload = { type: "CMD_EXEC", action: { type: "DAILY_BRIEF" } };
    if (activeView !== "workspace") {
      pendingPostRef.current = payload;
      setActiveView("workspace");
    } else {
      postToWorkspace(payload);
    }
  }, [activeView, postToWorkspace]);

  const openTimeMachine = useCallback(
    (tradeDate) => {
      const payload = { type: "CMD_EXEC", action: { type: "TIME_MACHINE", date: tradeDate } };
      if (activeView !== "workspace") {
        pendingPostRef.current = payload;
        setActiveView("workspace");
      } else {
        postToWorkspace(payload);
      }
    },
    [activeView, postToWorkspace]
  );

  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginErr("");
    try {
      const resp = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: loginUsername, password: loginPassword }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setLoginErr(data.detail || "登录失败");
        return;
      }
      localStorage.setItem("fintech_jwt", data.access_token);
      localStorage.setItem("jwt_token", data.access_token);
      const usr = { username: data.username, role: data.role };
      localStorage.setItem("fintech_user", JSON.stringify(usr));
      setToken(data.access_token);
      setAuthUser(usr);
      setLoginPassword("");
      setShowLoginModal(false);
      postToWorkspace({ type: "AUTH_SYNC", token: data.access_token, user: usr });
    } catch (err) {
      setLoginErr(String(err));
    }
  };

  const handleLogout = () => {
    localStorage.removeItem("fintech_jwt");
    localStorage.removeItem("jwt_token");
    localStorage.removeItem("fintech_user");
    setToken("");
    setAuthUser(null);
    postToWorkspace({ type: "AUTH_SYNC", token: "", user: null });
  };

  const isLight = theme === "light";

  return (
    <div
      className="app-shell"
      style={{
        background: isLight ? "#f5f6f8" : "#020617",
      }}
    >
      <TopControlBar
        activeView={activeView}
        setActiveView={setActiveView}
        model={model}
        setModel={setModel}
        theme={theme}
        onToggleTheme={toggleTheme}
        onOpenCmdK={() => {
          setCmdOpen(true);
          setCmdQuery("");
          setCmdIdx(0);
        }}
        onOpenTimeMachine={openTimeMachine}
        onOpenDailyBrief={openDailyBrief}
        regime={regime}
        wsStatus={wsStatus}
        lastTick={lastTick}
        permInfo={permInfo}
        authUser={authUser}
        onLoginClick={() => setShowLoginModal(true)}
        onLogout={handleLogout}
      />

      {activeView === "workspace" ? (
        <WorkspaceFrame model={model} frameRef={iframeRef} />
      ) : (
        <GovernanceInspector model={model} token={token} permInfo={permInfo} theme={theme} />
      )}

      {/* Global Ctrl+K Command Palette */}
      {cmdOpen && (
        <div
          onClick={() => setCmdOpen(false)}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(2,6,23,0.62)",
            backdropFilter: "blur(4px)",
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "center",
            paddingTop: "10vh",
            zIndex: 9998,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "92%",
              maxWidth: 620,
              background: isLight ? "#ffffff" : "#0f172a",
              border: `1px solid ${isLight ? "#cbd5e1" : "#334155"}`,
              borderRadius: 14,
              boxShadow: "0 20px 50px rgba(0,0,0,0.45)",
              overflow: "hidden",
              color: isLight ? "#0f172a" : "#f8fafc",
              fontFamily: "system-ui, -apple-system, sans-serif",
            }}
          >
            <div style={{ padding: "12px 16px", borderBottom: `1px solid ${isLight ? "#e2e8f0" : "#1e293b"}`, display: "flex", alignItems: "center", gap: 10 }}>
              <span style={{ fontSize: 16 }}>🔍</span>
              <input
                ref={cmdInputRef}
                value={cmdQuery}
                onChange={(e) => {
                  setCmdQuery(e.target.value);
                  setCmdIdx(0);
                }}
                onKeyDown={(e) => {
                  if (e.key === "ArrowDown") {
                    e.preventDefault();
                    setCmdIdx((i) => Math.min(i + 1, Math.max(0, filteredCommands.length - 1)));
                  } else if (e.key === "ArrowUp") {
                    e.preventDefault();
                    setCmdIdx((i) => Math.max(i - 1, 0));
                  } else if (e.key === "Enter" && filteredCommands[cmdIdx]) {
                    e.preventDefault();
                    executeCommand(filteredCommands[cmdIdx]);
                  }
                }}
                placeholder="输入资产名/代码 (如 沪深300 / 黄金)、特征名 (如 股债相关)、X01 或历史年份 (如 2008 / 2020)..."
                style={{
                  flex: 1,
                  border: "none",
                  outline: "none",
                  background: "transparent",
                  color: isLight ? "#0f172a" : "#f8fafc",
                  fontSize: 14,
                }}
              />
              <kbd style={{ fontSize: 11, padding: "2px 6px", borderRadius: 4, background: isLight ? "#f1f5f9" : "#1e293b", color: "#64748b" }}>ESC</kbd>
            </div>
            <div style={{ maxHeight: 380, overflowY: "auto", padding: 6 }}>
              {filteredCommands.length === 0 ? (
                <div style={{ padding: 20, textAlign: "center", color: "#64748b", fontSize: 13 }}>未找到匹配项</div>
              ) : (
                filteredCommands.map((item, idx) => (
                  <div
                    key={item.id}
                    onMouseEnter={() => setCmdIdx(idx)}
                    onClick={() => executeCommand(item)}
                    style={{
                      padding: "8px 12px",
                      borderRadius: 8,
                      cursor: "pointer",
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 10,
                      background: idx === cmdIdx ? (isLight ? "#eff6ff" : "rgba(37,99,235,0.25)") : "transparent",
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 13, fontWeight: 600, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {item.title}
                      </div>
                      <div style={{ fontSize: 11.5, color: isLight ? "#64748b" : "#94a3b8", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {item.sub}
                      </div>
                    </div>
                    <span
                      style={{
                        fontSize: 11,
                        padding: "2px 8px",
                        borderRadius: 999,
                        background: isLight ? "#f1f5f9" : "#1e293b",
                        color: isLight ? "#334155" : "#93c5fd",
                        fontWeight: 600,
                        flexShrink: 0,
                      }}
                    >
                      {item.kind}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Unified JWT Login Modal */}
      {showLoginModal && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(2,6,23,0.72)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 9999,
          }}
        >
          <form
            onSubmit={handleLogin}
            style={{
              background: isLight ? "#ffffff" : "#0f172a",
              border: `1px solid ${isLight ? "#cbd5e1" : "#334155"}`,
              borderRadius: 16,
              padding: 22,
              width: "calc(100% - 24px)",
              maxWidth: 360,
              color: isLight ? "#0f172a" : "#f8fafc",
              fontFamily: "system-ui, sans-serif",
              boxShadow: "0 20px 45px rgba(0,0,0,0.4)",
            }}
          >
            <h3 style={{ margin: "0 0 8px 0", fontSize: 16 }}>JWT 角色认证（全站单点生效）</h3>
            <p style={{ margin: "0 0 12px 0", fontSize: 12, color: isLight ? "#64748b" : "#94a3b8", lineHeight: 1.5 }}>
              登录一次即同时解锁「模块 5 实时流与告警处置」「模块 6 异常隔离样本原值解敏」与「治理中心角色矩阵」。
            </p>
            <div style={{ marginBottom: 10 }}>
              <label style={{ display: "block", fontSize: 12, color: isLight ? "#475569" : "#94a3b8", marginBottom: 4 }}>账号 (admin / analyst)</label>
              <input
                value={loginUsername}
                onChange={(e) => setLoginUsername(e.target.value)}
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  background: isLight ? "#f8fafc" : "#1e293b",
                  border: `1px solid ${isLight ? "#cbd5e1" : "#475569"}`,
                  borderRadius: 6,
                  padding: "7px 10px",
                  color: isLight ? "#0f172a" : "#fff",
                }}
              />
            </div>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: "block", fontSize: 12, color: isLight ? "#475569" : "#94a3b8", marginBottom: 4 }}>密码 (本地 .env 或运行时密钥)</label>
              <input
                type="password"
                value={loginPassword}
                onChange={(e) => setLoginPassword(e.target.value)}
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  background: isLight ? "#f8fafc" : "#1e293b",
                  border: `1px solid ${isLight ? "#cbd5e1" : "#475569"}`,
                  borderRadius: 6,
                  padding: "7px 10px",
                  color: isLight ? "#0f172a" : "#fff",
                }}
              />
            </div>
            {loginErr && <div style={{ color: "#ef4444", fontSize: 12, marginBottom: 10 }}>{loginErr}</div>}
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button
                type="button"
                onClick={() => setShowLoginModal(false)}
                style={{
                  background: "transparent",
                  color: isLight ? "#475569" : "#94a3b8",
                  border: `1px solid ${isLight ? "#cbd5e1" : "#334155"}`,
                  borderRadius: 6,
                  padding: "6px 12px",
                  cursor: "pointer",
                }}
              >
                取消
              </button>
              <button
                type="submit"
                style={{
                  background: "#2563eb",
                  color: "#fff",
                  border: "none",
                  borderRadius: 6,
                  padding: "6px 14px",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                登录认证
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

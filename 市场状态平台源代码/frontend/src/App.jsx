import React, { useCallback, useEffect, useState } from "react";
import TopControlBar from "./components/TopControlBar";
import GovernanceInspector from "./components/GovernanceInspector";

export default function App() {
  const [activeView, setActiveView] = useState("workspace");
  const [model, setModel] = useState("2x2");
  const [regime, setRegime] = useState(null);
  const [permInfo, setPermInfo] = useState(null);
  const [wsStatus, setWsStatus] = useState("CONNECTING");
  const [lastTick, setLastTick] = useState(null);
  const [token, setToken] = useState(() => localStorage.getItem("fintech_jwt") || "");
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

  const refreshState = useCallback(async () => {
    const hdrs = token ? { Authorization: `Bearer ${token}` } : {};
    try {
      const [regRes, permRes] = await Promise.all([
        fetch(`/api/v1/regimes/current?model=${model}`),
        fetch("/api/v1/auth/permissions", { headers: hdrs }),
      ]);
      if (regRes.ok) setRegime(await regRes.json());
      if (permRes.ok) setPermInfo(await permRes.json());
    } catch {
      // keep existing UI state on transient errors
    }
  }, [model, token]);

  useEffect(() => {
    refreshState();
  }, [refreshState]);

  useEffect(() => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/realtime`;
    let ws = null;
    let retryTimer = null;
    let unmounted = false;

    const connect = () => {
      if (unmounted) return;
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsStatus("CONNECTED");
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "stream_tick") {
            setLastTick(msg);
          }
        } catch {
          // ignore non-json frames
        }
      };
      ws.onclose = () => {
        setWsStatus("DISCONNECTED");
        if (!unmounted) retryTimer = setTimeout(connect, 3000);
      };
    };
    connect();

    return () => {
      unmounted = true;
      if (retryTimer) clearTimeout(retryTimer);
      if (ws) ws.close();
    };
  }, []);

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
      const usr = { username: data.username, role: data.role };
      localStorage.setItem("fintech_user", JSON.stringify(usr));
      setToken(data.access_token);
      setAuthUser(usr);
      setLoginPassword("");
      setShowLoginModal(false);
    } catch (err) {
      setLoginErr(String(err));
    }
  };

  const handleLogout = () => {
    localStorage.removeItem("fintech_jwt");
    localStorage.removeItem("fintech_user");
    setToken("");
    setAuthUser(null);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100vh", width: "100vw", overflow: "hidden", background: "#020617" }}>
      <TopControlBar
        activeView={activeView}
        setActiveView={setActiveView}
        model={model}
        setModel={setModel}
        regime={regime}
        wsStatus={wsStatus}
        lastTick={lastTick}
        permInfo={permInfo}
        authUser={authUser}
        onLoginClick={() => setShowLoginModal(true)}
        onLogout={handleLogout}
      />

      {activeView === "workspace" ? (
        <iframe
          key={model}
          title="Market Regime Full Research Workspace"
          src={`/static/standalone.html?model=${encodeURIComponent(model)}`}
          style={{ flex: 1, width: "100%", border: "none", display: "block" }}
        />
      ) : (
        <GovernanceInspector model={model} token={token} permInfo={permInfo} />
      )}

      {showLoginModal && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(2,6,23,0.75)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 9999,
          }}
        >
          <form
            onSubmit={handleLogin}
            style={{
              background: "#0f172a",
              border: "1px solid #334155",
              borderRadius: 12,
              padding: 22,
              width: 340,
              color: "#f8fafc",
              fontFamily: "system-ui, sans-serif",
            }}
          >
            <h3 style={{ margin: "0 0 12px 0", fontSize: 16 }}>JWT 角色认证与数据权限解锁</h3>
            <div style={{ marginBottom: 10 }}>
              <label style={{ display: "block", fontSize: 12, color: "#94a3b8", marginBottom: 4 }}>账号 (admin / analyst)</label>
              <input
                value={loginUsername}
                onChange={(e) => setLoginUsername(e.target.value)}
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  background: "#1e293b",
                  border: "1px solid #475569",
                  borderRadius: 6,
                  padding: "6px 10px",
                  color: "#fff",
                }}
              />
            </div>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: "block", fontSize: 12, color: "#94a3b8", marginBottom: 4 }}>密码 (.env 或运行时密钥)</label>
              <input
                type="password"
                value={loginPassword}
                onChange={(e) => setLoginPassword(e.target.value)}
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  background: "#1e293b",
                  border: "1px solid #475569",
                  borderRadius: 6,
                  padding: "6px 10px",
                  color: "#fff",
                }}
              />
            </div>
            {loginErr && <div style={{ color: "#f87171", fontSize: 12, marginBottom: 10 }}>{loginErr}</div>}
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button
                type="button"
                onClick={() => setShowLoginModal(false)}
                style={{
                  background: "transparent",
                  color: "#94a3b8",
                  border: "1px solid #334155",
                  borderRadius: 6,
                  padding: "5px 12px",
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
                  padding: "5px 14px",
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

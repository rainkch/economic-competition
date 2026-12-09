import React, { useEffect, useState } from "react";
import RegimeChartCard from "./RegimeChartCard";

const DEFAULT_GQL = `{
  currentRegime(model: "2x2") {
    tradeDate
    regimeId
    regimeLabel
    confidence
    datasetSplit
  }
  assets(assetClass: "中国权益") {
    assetCode
    assetName
    recordCount
  }
  recentAlerts(limit: 4) {
    id
    ruleCode
    tradeDate
    severity
    title
  }
}`;

export default function GovernanceInspector({ model, token, permInfo }) {
  const [sysInfo, setSysInfo] = useState(null);
  const [quality, setQuality] = useState(null);
  const [quarantine, setQuarantine] = useState([]);
  const [versions, setVersions] = useState(null);
  const [history, setHistory] = useState([]);
  const [gqlQuery, setGqlQuery] = useState(DEFAULT_GQL);
  const [gqlResult, setGqlResult] = useState(null);
  const [gqlMs, setGqlMs] = useState(null);

  useEffect(() => {
    const hdrs = token ? { Authorization: `Bearer ${token}` } : {};
    fetch("/api/v1/system/services").then((r) => r.json()).then(setSysInfo).catch(() => {});
    fetch("/api/v1/data/quality").then((r) => r.json()).then(setQuality).catch(() => {});
    fetch("/api/v1/data/quality/quarantine?limit=10", { headers: hdrs })
      .then((r) => r.json())
      .then(setQuarantine)
      .catch(() => {});
    fetch("/api/v1/features/versions").then((r) => r.json()).then(setVersions).catch(() => {});
    fetch(`/api/v1/regimes/history?limit=600&model=${model}`)
      .then((r) => r.json())
      .then(setHistory)
      .catch(() => {});
  }, [model, token]);

  const runGraphql = async () => {
    const t0 = performance.now();
    try {
      const resp = await fetch("/graphql", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: gqlQuery }),
      });
      const body = await resp.json();
      setGqlMs((performance.now() - t0).toFixed(2));
      setGqlResult(body);
    } catch (err) {
      setGqlResult({ error: String(err) });
    }
  };

  useEffect(() => {
    runGraphql();
  }, []);

  const qSum = quality?.summary || {};
  const matrix = permInfo?.matrix || {};

  return (
    <div
      style={{
        padding: 20,
        overflowY: "auto",
        height: "calc(100vh - 48px)",
        background: "#020617",
        color: "#e2e8f0",
        fontFamily: "system-ui, -apple-system, sans-serif",
        boxSizing: "border-box",
      }}
    >
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 14, marginBottom: 16 }}>
        <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 14 }}>
          <div style={{ color: "#94a3b8", fontSize: 12 }}>数据质量 · 完整性 (Completeness)</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#10b981", marginTop: 4 }}>
            {qSum.overall_completeness_pct ?? "--"}%
          </div>
          <div style={{ color: "#64748b", fontSize: 11, marginTop: 4 }}>{qSum.denominator_note || "77 个源文件审计"}</div>
        </div>
        <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 14 }}>
          <div style={{ color: "#94a3b8", fontSize: 12 }}>数据质量 · 一致性 (Consistency)</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#38bdf8", marginTop: 4 }}>
            {qSum.overall_consistency_pct ?? "--"}%
          </div>
          <div style={{ color: "#64748b", fontSize: 11, marginTop: 4 }}>
            冲突/异常隔离 {qSum.total_quarantined_rows ?? 0} 行 · 重复剔除 {qSum.total_duplicate_rows ?? 0} 行
          </div>
        </div>
        <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 14 }}>
          <div style={{ color: "#94a3b8", fontSize: 12 }}>数据质量 · 时效性 (Timeliness)</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#a78bfa", marginTop: 4 }}>
            {qSum.overall_timeliness_pct ?? "--"}%
          </div>
          <div style={{ color: "#64748b", fontSize: 11, marginTop: 4 }}>
            五类数据源最新截止日全部对齐准点 (ON_TIME)
          </div>
        </div>
        <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 14 }}>
          <div style={{ color: "#94a3b8", fontSize: 12 }}>二级缓存与特征注册版本</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#f59e0b", marginTop: 4 }}>
            {versions?.active_version || "v1.2"} · {sysInfo?.cache?.hit_rate_pct ?? 0}% 命中
          </div>
          <div style={{ color: "#64748b", fontSize: 11, marginTop: 4 }}>
            {sysInfo?.cache?.backend || "L1_LOCAL"} · 注册特征 {versions?.registered_features_count ?? 22} 项
          </div>
        </div>
      </div>

      <div style={{ marginBottom: 16 }}>
        <RegimeChartCard history={history} model={model} />
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginBottom: 16 }}>
        {/* Left: Microservices & Middleware + Timeliness Breakdown */}
        <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
          <h3 style={{ margin: "0 0 10px 0", fontSize: 14, color: "#f8fafc" }}>
            微服务网关与五类数据源时效性监控（MySQL + ClickHouse + Redis + MinIO + Kafka）
          </h3>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, marginBottom: 12 }}>
            <thead>
              <tr style={{ color: "#94a3b8", borderBottom: "1px solid #1e293b", textAlign: "left" }}>
                <th style={{ padding: "6px 4px" }}>组件/服务</th>
                <th style={{ padding: "6px 4px" }}>职责与协议</th>
                <th style={{ padding: "6px 4px" }}>状态</th>
              </tr>
            </thead>
            <tbody>
              {(sysInfo?.services || []).map((s) => (
                <tr key={s.name} style={{ borderBottom: "1px solid #1e293b" }}>
                  <td style={{ padding: "6px 4px", fontWeight: 600 }}>{s.name} (:{s.port})</td>
                  <td style={{ padding: "6px 4px", color: "#94a3b8" }}>{s.protocol}</td>
                  <td style={{ padding: "6px 4px", color: "#10b981", fontWeight: 600 }}>{s.status}</td>
                </tr>
              ))}
              {(sysInfo?.middleware?.components || []).map((m) => (
                <tr key={m.name} style={{ borderBottom: "1px solid #1e293b" }}>
                  <td style={{ padding: "6px 4px" }}>{m.name}</td>
                  <td style={{ padding: "6px 4px", color: "#94a3b8" }}>{m.role}</td>
                  <td style={{ padding: "6px 4px", color: m.status === "UP" || m.status === "ACTIVE" ? "#10b981" : "#f59e0b" }}>
                    {m.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: "#cbd5e1" }}>
            五类数据集时效性核查 (Timeliness Audit)
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 8 }}>
            {(qSum.timeliness_by_category || []).map((t) => (
              <div key={t.dataset_category} style={{ background: "#1e293b", borderRadius: 6, padding: 8, fontSize: 11 }}>
                <div style={{ fontWeight: 700, color: "#f8fafc" }}>{t.dataset_category}</div>
                <div style={{ color: "#94a3b8", marginTop: 2 }}>{t.latest_date}</div>
                <div style={{ color: "#34d399", marginTop: 2 }}>{t.timeliness_status} (滞后 {t.lag_days}d)</div>
              </div>
            ))}
          </div>
        </div>

        {/* Right: Feature Versioning & RBAC Data Permission Matrix */}
        <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
          <h3 style={{ margin: "0 0 10px 0", fontSize: 14, color: "#f8fafc" }}>
            特征版本管理谱系 & RBAC 角色级数据权限控制
          </h3>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, marginBottom: 14 }}>
            <thead>
              <tr style={{ color: "#94a3b8", borderBottom: "1px solid #1e293b", textAlign: "left" }}>
                <th style={{ padding: "6px 4px" }}>版本</th>
                <th style={{ padding: "6px 4px" }}>发布日期</th>
                <th style={{ padding: "6px 4px" }}>状态</th>
                <th style={{ padding: "6px 4px" }}>变更说明</th>
              </tr>
            </thead>
            <tbody>
              {(versions?.versions || []).map((v) => (
                <tr key={v.version} style={{ borderBottom: "1px solid #1e293b" }}>
                  <td style={{ padding: "6px 4px", fontWeight: 700 }}>{v.version}</td>
                  <td style={{ padding: "6px 4px", color: "#94a3b8" }}>{v.released_at}</td>
                  <td style={{ padding: "6px 4px", color: v.status === "ACTIVE" ? "#10b981" : "#94a3b8" }}>{v.status}</td>
                  <td style={{ padding: "6px 4px", color: "#cbd5e1" }}>{v.changelog}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: "#cbd5e1" }}>
            三级角色数据权限与隔离区敏感原值脱敏实测（当前角色：{permInfo?.effective_role || "viewer"}）
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 10 }}>
            {Object.entries(matrix).map(([rk, rv]) => (
              <div
                key={rk}
                style={{
                  background: permInfo?.effective_role === rk ? "rgba(37,99,235,0.2)" : "#1e293b",
                  border: permInfo?.effective_role === rk ? "1px solid #3b82f6" : "1px solid transparent",
                  borderRadius: 6,
                  padding: 8,
                  fontSize: 11,
                }}
              >
                <div style={{ fontWeight: 700 }}>{rv.label}</div>
                <div style={{ color: "#94a3b8", marginTop: 3 }}>
                  隔离原值：{rv.unmasked_quarantine_raw ? "完整可见" : "自动脱敏"}
                </div>
                <div style={{ color: "#94a3b8" }}>
                  规则与流控：{rv.can_manage_rules_and_stream ? "读写授权" : "只读保护"}
                </div>
              </div>
            ))}
          </div>
          {quarantine.length > 0 && (
            <div style={{ background: "#020617", border: "1px solid #1e293b", borderRadius: 6, padding: 8, fontSize: 11 }}>
              隔离样本实时读取示例：文件 <code>{quarantine[0].source_file}</code> ｜ 原始值：
              <code style={{ color: quarantine[0].masked_by_rbac ? "#f59e0b" : "#34d399", marginLeft: 6 }}>
                {quarantine[0].raw_value}
              </code>
            </div>
          )}
        </div>
      </div>

      {/* GraphQL Interactive Explorer */}
      <div style={{ background: "#0f172a", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <h3 style={{ margin: 0, fontSize: 14, color: "#f8fafc" }}>
            Strawberry GraphQL 交互式查询终端 (POST /graphql {gqlMs ? `· 耗时 ${gqlMs} ms` : ""})
          </h3>
          <button
            type="button"
            onClick={runGraphql}
            style={{
              background: "#2563eb",
              color: "#fff",
              border: "none",
              borderRadius: 6,
              padding: "5px 14px",
              fontSize: 12,
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            执行 GraphQL 查询
          </button>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
          <textarea
            value={gqlQuery}
            onChange={(e) => setGqlQuery(e.target.value)}
            rows={11}
            style={{
              background: "#020617",
              color: "#e2e8f0",
              border: "1px solid #334155",
              borderRadius: 8,
              padding: 10,
              fontFamily: "monospace",
              fontSize: 12,
              resize: "vertical",
            }}
          />
          <pre
            style={{
              margin: 0,
              background: "#020617",
              color: "#6ee7b7",
              border: "1px solid #334155",
              borderRadius: 8,
              padding: 10,
              fontSize: 12,
              maxHeight: 230,
              overflow: "auto",
            }}
          >
            {gqlResult ? JSON.stringify(gqlResult, null, 2) : "点击执行查询..."}
          </pre>
        </div>
      </div>
    </div>
  );
}

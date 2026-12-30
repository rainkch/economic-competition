import React, { useEffect, useState } from "react";
import RegimeChartCard from "./RegimeChartCard";

const buildDefaultGql = (mode) => `{
  currentRegime(model: "${mode}") {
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
  recentAlerts(limit: 4, model: "${mode}") {
    id
    ruleCode
    tradeDate
    severity
    title
  }
}`;

export default function GovernanceInspector({ model, token, permInfo, theme = "dark" }) {
  const isLight = theme === "light";
  const [sysInfo, setSysInfo] = useState(null);
  const [quality, setQuality] = useState(null);
  const [quarantine, setQuarantine] = useState([]);
  const [versions, setVersions] = useState(null);
  const [history, setHistory] = useState([]);
  const [gqlQuery, setGqlQuery] = useState(() => buildDefaultGql(model));
  const [gqlDirty, setGqlDirty] = useState(false);
  const [gqlResult, setGqlResult] = useState(null);
  const [gqlMs, setGqlMs] = useState(null);
  const [apiTab, setApiTab] = useState("graphql"); // "graphql" | "openapi"

  useEffect(() => {
    const hdrs = token ? { Authorization: `Bearer ${token}` } : {};
    fetch("/api/v1/system/services").then((r) => (r.ok ? r.json() : null)).then(setSysInfo).catch(() => {});
    fetch("/api/v1/data/quality").then((r) => (r.ok ? r.json() : null)).then(setQuality).catch(() => {});
    fetch("/api/v1/data/quality/quarantine?limit=10", { headers: hdrs })
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setQuarantine(Array.isArray(d) ? d : []))
      .catch(() => {});
    fetch("/api/v1/features/versions").then((r) => (r.ok ? r.json() : null)).then(setVersions).catch(() => {});
    fetch(`/api/v1/regimes/history?limit=600&model=${model}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setHistory(Array.isArray(d) ? d : []))
      .catch(() => {});
  }, [model, token]);

  const runGraphql = async (queryOverride) => {
    const qText = typeof queryOverride === "string" ? queryOverride : gqlQuery;
    const t0 = performance.now();
    try {
      const resp = await fetch("/graphql", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: qText }),
      });
      const body = await resp.json();
      setGqlMs((performance.now() - t0).toFixed(2));
      setGqlResult(body);
    } catch (err) {
      setGqlResult({ error: String(err) });
    }
  };

  useEffect(() => {
    if (!gqlDirty) {
      const nextQ = buildDefaultGql(model);
      setGqlQuery(nextQ);
      runGraphql(nextQ);
    }
  }, [model]);

  const qSum = quality?.summary || {};
  const matrix = permInfo?.matrix || {};
  const cardBg = isLight ? "#ffffff" : "#0f172a";
  const borderCol = isLight ? "#e2e8f0" : "#1e293b";
  const subBg = isLight ? "#f8fafc" : "#1e293b";
  const textMain = isLight ? "#0f172a" : "#f8fafc";
  const textMuted = isLight ? "#64748b" : "#94a3b8";

  return (
    <div
      className="gov-inspector"
      style={{
        background: isLight ? "#f5f5f7" : "#020617",
        color: textMain,
        fontFamily: "system-ui, -apple-system, sans-serif",
      }}
    >
      <div className="gov-kpi-grid">
        <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 14, minWidth: 0 }}>
          <div style={{ color: textMuted, fontSize: 12 }}>数据质量 · 完整性 (Completeness)</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#10b981", marginTop: 4 }}>
            {qSum.overall_completeness_pct ?? "--"}%
          </div>
          <div style={{ color: textMuted, fontSize: 11, marginTop: 4 }}>{qSum.denominator_note || "等待数据质量明细"}</div>
          {qSum.physical_files != null && qSum.audit_items != null && <div style={{ color: textMuted, fontSize: 11, marginTop: 4 }}>原始文件 {qSum.physical_files} 份 · 指纹审计 {qSum.audit_items} 项</div>}
        </div>
        <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 14, minWidth: 0 }}>
          <div style={{ color: textMuted, fontSize: 12 }}>数据质量 · 一致性 (Consistency)</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#0284c7", marginTop: 4 }}>
            {qSum.overall_consistency_pct ?? "--"}%
          </div>
          <div style={{ color: textMuted, fontSize: 11, marginTop: 4 }}>
            冲突/异常隔离 {qSum.total_quarantined_rows ?? 0} 行 · 重复剔除 {qSum.total_duplicate_rows ?? 0} 行
          </div>
        </div>
        <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 14, minWidth: 0 }}>
          <div style={{ color: textMuted, fontSize: 12 }}>按各类截止日计算的时效达标率</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#7c3aed", marginTop: 4 }}>
            {qSum.overall_timeliness_pct ?? "--"}%
          </div>
          <div style={{ color: textMuted, fontSize: 11, marginTop: 4 }}>
            {qSum.category_count ? `${qSum.on_time_categories} / ${qSum.category_count} 类达标 · 允许滞后 ${qSum.timeliness_tolerance_days} 个自然日` : "等待时效核查结果"}
          </div>
        </div>
        <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 14, minWidth: 0 }}>
          <div style={{ color: textMuted, fontSize: 12 }}>二级缓存与特征注册版本</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: "#d97706", marginTop: 4 }}>
            {versions?.active_version || "v1.2"} · {sysInfo?.cache?.hit_rate_pct ?? 0}% 命中
          </div>
          <div style={{ color: textMuted, fontSize: 11, marginTop: 4 }}>
            {sysInfo?.cache?.backend || "L1_LOCAL"} · 注册特征 {versions?.registered_features_count ?? 22} 项
          </div>
        </div>
      </div>

      <div style={{ marginBottom: 16 }}>
        <RegimeChartCard history={history} model={model} theme={theme} />
      </div>

      <div className="gov-two-col">
        <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 16, minWidth: 0 }}>
          <h3 style={{ margin: "0 0 10px 0", fontSize: 14, color: textMain }}>
            微服务网关与五类数据源时效性监控（MySQL + ClickHouse + Redis + MinIO + Kafka）
          </h3>
          <div className="gov-table-scroll">
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, marginBottom: 12 }}>
            <thead>
              <tr style={{ color: textMuted, borderBottom: `1px solid ${borderCol}`, textAlign: "left" }}>
                <th style={{ padding: "6px 4px" }}>组件/服务</th>
                <th style={{ padding: "6px 4px" }}>职责与协议</th>
                <th style={{ padding: "6px 4px" }}>状态</th>
              </tr>
            </thead>
            <tbody>
              {(sysInfo?.services || []).map((s) => (
                <tr key={s.name} style={{ borderBottom: `1px solid ${borderCol}` }}>
                  <td style={{ padding: "6px 4px", fontWeight: 600 }}>{s.name} (:{s.port})</td>
                  <td style={{ padding: "6px 4px", color: textMuted }}>{s.protocol}</td>
                  <td style={{ padding: "6px 4px", color: "#10b981", fontWeight: 600 }}>{s.status}</td>
                </tr>
              ))}
              {(sysInfo?.middleware?.components || []).map((m) => (
                <tr key={m.name} style={{ borderBottom: `1px solid ${borderCol}` }}>
                  <td style={{ padding: "6px 4px" }}>{m.name}</td>
                  <td style={{ padding: "6px 4px", color: textMuted }}>{m.role}</td>
                  <td style={{ padding: "6px 4px", color: m.status === "UP" || m.status === "ACTIVE" ? "#10b981" : "#d97706" }}>
                    {m.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>

          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: textMain }}>
            五类数据的可用日期与考核截止日
          </div>
          <div className="gov-time-grid">
            {(qSum.timeliness_by_category || []).map((t) => (
              <div key={t.dataset_category} style={{ background: subBg, border: `1px solid ${borderCol}`, borderRadius: 6, padding: 8, fontSize: 11 }}>
                <div style={{ fontWeight: 700, color: textMain }}>{{price:"资产价格",derived:"衍生指标",calendar:"宏观日历",news:"新闻与舆情",report:"研报"}[t.dataset_category] ?? t.dataset_category}</div>
                <div style={{ color: textMuted, marginTop: 2 }}>{t.dataset_category === "calendar" ? "已有实际值至" : "最新记录至"} {t.latest_date || "—"}</div>
                <div style={{ color: textMuted }}>截止 {t.target_cutoff_date || "—"}</div>
                <div style={{ color: t.timeliness_status === "ON_TIME" ? (isLight ? "#06745b" : "#34d399") : (isLight ? "#aa5000" : "#ffbf6e"), marginTop: 2, fontWeight: 600 }}>
                  {t.timeliness_status === "ON_TIME" ? "达标" : t.lag_days == null ? "缺少日期" : "未达标"}{t.lag_days != null ? ` · 滞后 ${t.lag_days} 天` : ""}
                </div>
                {t.scheduled_through && <div style={{ color: textMuted }}>另有排期至 {t.scheduled_through}</div>}
              </div>
            ))}
          </div>
        </div>

        <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 16, minWidth: 0 }}>
          <h3 style={{ margin: "0 0 10px 0", fontSize: 14, color: textMain }}>
            特征版本管理谱系 & RBAC 角色级数据权限控制
          </h3>
          <div className="gov-table-scroll">
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, marginBottom: 14 }}>
            <thead>
              <tr style={{ color: textMuted, borderBottom: `1px solid ${borderCol}`, textAlign: "left" }}>
                <th style={{ padding: "6px 4px" }}>版本</th>
                <th style={{ padding: "6px 4px" }}>发布日期</th>
                <th style={{ padding: "6px 4px" }}>状态</th>
                <th style={{ padding: "6px 4px" }}>变更说明</th>
              </tr>
            </thead>
            <tbody>
              {(versions?.versions || []).map((v) => (
                <tr key={v.version} style={{ borderBottom: `1px solid ${borderCol}` }}>
                  <td style={{ padding: "6px 4px", fontWeight: 700 }}>{v.version}</td>
                  <td style={{ padding: "6px 4px", color: textMuted }}>{v.released_at}</td>
                  <td style={{ padding: "6px 4px", color: v.status === "ACTIVE" ? "#10b981" : textMuted, fontWeight: 600 }}>{v.status}</td>
                  <td style={{ padding: "6px 4px" }}>{v.changelog}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>

          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: textMain }}>
            三级角色数据权限与隔离区敏感原值脱敏实测（当前角色：{permInfo?.effective_role || "viewer"}）
          </div>
          <div className="gov-rbac-grid">
            {Object.entries(matrix).map(([rk, rv]) => (
              <div
                key={rk}
                style={{
                  background: permInfo?.effective_role === rk ? "rgba(37,99,235,0.14)" : subBg,
                  border: permInfo?.effective_role === rk ? "1px solid #3b82f6" : `1px solid ${borderCol}`,
                  borderRadius: 6,
                  padding: 8,
                  fontSize: 11,
                }}
              >
                <div style={{ fontWeight: 700 }}>{rv.label}</div>
                <div style={{ color: textMuted, marginTop: 3 }}>
                  隔离原值：{rv.unmasked_quarantine_raw ? "完整可见" : "自动脱敏"}
                </div>
                <div style={{ color: textMuted }}>
                  规则与流控：{rv.can_manage_rules_and_stream ? "读写授权" : "只读保护"}
                </div>
              </div>
            ))}
          </div>
          {quarantine.length > 0 && (
            <div style={{ background: subBg, border: `1px solid ${borderCol}`, borderRadius: 6, padding: 8, fontSize: 11 }}>
              隔离样本实时读取示例：文件 <code>{quarantine[0].source_file}</code> ｜ 原始值：
              <code style={{ color: quarantine[0].masked_by_rbac ? "#d97706" : "#10b981", marginLeft: 6, fontWeight: 700 }}>
                {quarantine[0].raw_value}
              </code>
            </div>
          )}
        </div>
      </div>

      <div style={{ background: cardBg, border: `1px solid ${borderCol}`, borderRadius: 14, padding: 16, minWidth: 0 }}>
        <div className="gov-gql-head">
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <h3 style={{ margin: 0, fontSize: 14, color: textMain }}>
              开发者接口交互中心
            </h3>
            <div
              className="top-view-pill"
              style={{
                background: isLight ? "rgba(229,229,234,0.76)" : "#1e293b",
                border: `1px solid ${borderCol}`,
              }}
            >
              <button
                type="button"
                onClick={() => setApiTab("graphql")}
                style={{
                  background: apiTab === "graphql" ? (isLight ? "#ffffff" : "#2563eb") : "transparent",
                  color: apiTab === "graphql" ? (isLight ? "#0f172a" : "#ffffff") : textMuted,
                }}
              >
                ⚡ GraphQL 查询台 {gqlMs && apiTab === "graphql" ? `(${gqlMs}ms)` : ""}
              </button>
              <button
                type="button"
                onClick={() => setApiTab("openapi")}
                style={{
                  background: apiTab === "openapi" ? (isLight ? "#ffffff" : "#2563eb") : "transparent",
                  color: apiTab === "openapi" ? (isLight ? "#0f172a" : "#ffffff") : textMuted,
                }}
              >
                📖 OpenAPI / Swagger (/docs)
              </button>
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <a
              href={apiTab === "graphql" ? "/graphql" : "/docs"}
              target="_blank"
              rel="noreferrer"
              style={{
                color: textMuted,
                border: `1px solid ${borderCol}`,
                borderRadius: 999,
                padding: "4px 11px",
                fontSize: 12,
                textDecoration: "none",
                fontWeight: 500,
              }}
            >
              新标签页打开 ↗
            </a>
            {apiTab === "graphql" && (
              <button
                type="button"
                onClick={() => runGraphql()}
                style={{
                  background: isLight ? "#1d1d1f" : "#2563eb",
                  color: "#fff",
                  border: "none",
                  borderRadius: 999,
                  padding: "5px 14px",
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                执行查询
              </button>
            )}
          </div>
        </div>

        {apiTab === "graphql" ? (
          <div className="gov-gql-grid">
            <textarea
              value={gqlQuery}
              onChange={(e) => {
                setGqlDirty(true);
                setGqlQuery(e.target.value);
              }}
              rows={11}
              style={{
                width: "100%",
                minWidth: 0,
                background: isLight ? "#f8fafc" : "#020617",
                color: textMain,
                border: `1px solid ${borderCol}`,
                borderRadius: 10,
                padding: 10,
                fontFamily: "monospace",
                fontSize: 12,
                resize: "vertical",
              }}
            />
            <pre
              style={{
                margin: 0,
                width: "100%",
                minWidth: 0,
                background: isLight ? "#0f172a" : "#020617",
                color: "#6ee7b7",
                border: `1px solid ${borderCol}`,
                borderRadius: 10,
                padding: 10,
                fontSize: 12,
                maxHeight: 230,
                overflow: "auto",
              }}
            >
              {gqlResult ? JSON.stringify(gqlResult, null, 2) : "点击执行查询..."}
            </pre>
          </div>
        ) : (
          <iframe
            title="OpenAPI Swagger Documentation"
            src="/docs"
            style={{
              width: "100%",
              height: 460,
              border: `1px solid ${borderCol}`,
              borderRadius: 10,
              background: "#ffffff",
            }}
          />
        )}
      </div>
    </div>
  );
}

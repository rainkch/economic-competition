async function loadMarketLayers() {
  const card = document.getElementById("macro-current");
  try {
    const response = await fetch("/api/v1/regimes/macro");
    if (!response.ok) throw Error("宏观快照暂不可用");
    const data = await response.json();
    const latest = data.last_five.at(-1);
    const number = (v, digits=2) => v == null ? "暂无" : Number(v).toFixed(digits);
    const percent = v => v == null ? "暂无" : number(v*100,1)+"%";
    const table = (id, rows) => {
      const body = document.getElementById(id);
      body.replaceChildren(...rows.map(values => {
        const row = document.createElement("tr");
        for (const value of values) {
          const cell = row.insertCell();
          cell.textContent = value;
        }
        return row;
      }));
    };
    const labelColors = { "复苏": "#10b981", "过热": "#f59e0b", "滞胀压力": "#ef4444", "衰退压力": "#3b82f6" };
    card.textContent = latest.label;
    card.style.color = labelColors[latest.label] || "#f8fafc";
    const bTag = document.getElementById("macro-boundary-tag");
    if (bTag) bTag.style.display = latest.boundary ? "inline-block" : "none";
    document.getElementById("macro-date").textContent = "截至 " + data.as_of;

    const ipVal = latest.ip_score == null ? "暂无" : (latest.ip_score >= 0 ? "+" : "") + number(latest.ip_score) + "%";
    const cpiVal = latest.cpi_score == null ? "暂无" : (latest.cpi_score >= 0 ? "+" : "") + number(latest.cpi_score) + " 个百分点";
    const rowCss = "display:flex;align-items:baseline;justify-content:space-between;flex-wrap:wrap;gap:4px 8px;padding:5px 9px;border-radius:6px;background:rgba(15,23,42,0.5);border:1px solid rgba(148,163,184,0.16)";
    document.getElementById("macro-axes").innerHTML = `
      <div style="${rowCss}">
        <span><span style="color:#94a3b8">工业产出 3M 平均环比：</span><b style="color:${(latest.ip_score||0)>=0?'#10b981':'#ef4444'}">${ipVal}</b></span>
        <span style="font-size:11.5px;color:#64748b">公布于 ${latest.ip_released || "—"}</span>
      </div>
      <div style="${rowCss}">
        <span><span style="color:#94a3b8">通胀动量 (CPI 3M)：</span><b style="color:${(latest.cpi_score||0)>0?'#f59e0b':'#38bdf8'}">${cpiVal}</b></span>
        <span style="font-size:11.5px;color:#64748b">公布于 ${latest.cpi_released || "—"}</span>
      </div>
    `;

    const isInverted = latest.vix_term_slope != null && latest.vix_term_slope > 0;
    const isHighPct = latest.vix_percentile != null && latest.vix_percentile >= 0.75;
    const rBadge = document.getElementById("macro-risk-badge");
    if (rBadge) {
      rBadge.textContent = isInverted ? "期限倒挂 · 急性恐慌" : isHighPct ? "分位偏高 · 警惕波动" : "升水常态 · 风险可控";
      rBadge.className = "tag " + (isInverted ? "tag-CRITICAL" : isHighPct ? "tag-WARNING" : "tag-SUCCESS");
    }
    document.getElementById("macro-risk").innerHTML = `
      <div style="${rowCss}">
        <span><span style="color:#94a3b8">美股 VIX：</span><b style="color:#f8fafc;font-size:15px">${number(latest.vix)}</b></span>
        <span style="font-size:12px;color:${isHighPct?'#f59e0b':'#38bdf8'}">三年滚动分位：<b>${percent(latest.vix_percentile)}</b></span>
      </div>
      <div style="${rowCss}">
        <span><span style="color:#94a3b8">中国 50ETF QVIX：</span><b style="color:#f8fafc;font-size:15px">${number(data.cn_last.cn_qvix_50etf)}</b></span>
        <span style="font-size:12px;color:#10b981">滚动分位：<b>${percent(data.cn_last.cn_qvix_percentile)}</b>（${data.cn_last.date}）</span>
      </div>
    `;
    const cellCss = "padding:4px 8px;border-radius:6px;background:rgba(15,23,42,0.38);border:1px solid rgba(148,163,184,0.14);min-width:0;overflow-wrap:anywhere";
    document.getElementById("macro-term").innerHTML = `
      <div style="${cellCss}"><span style="color:#94a3b8">VIX / VIX3M − 1：</span><b style="color:${isInverted?'#ef4444':'#10b981'}">${percent(latest.vix_term_slope)}</b></div>
      <div style="${cellCss}"><span style="color:#94a3b8">9日 / 30日：</span><b style="color:#e2e8f0">${number(latest.vix9d_ratio)}</b></div>
      <div style="${cellCss}"><span style="color:#94a3b8">20日已实现波动：</span><b style="color:#e2e8f0">${percent(latest.rv20)}</b></div>
      <div style="${cellCss}"><span style="color:#94a3b8">隐含与历史方差差：</span><b style="color:#cbd5e1">${number(latest.vrp_proxy,4)}</b></div>
    `;
    document.getElementById("macro-cn").textContent = "口径：VIX / VIX3M − 1 > 0 为期限倒挂（急性恐慌）；方差差 VRP = IV² − RV²。";
    table("macro-five",data.last_five.map(r=>[r.date,r.label,number(r.ip_score),number(r.cpi_score),number(r.vix)]));
    const v=data.validation, e=data.execution;
    const ci=e.rule_minus_gmm_ci;
    document.getElementById("macro-verification").textContent =
      "官方样本内可比较的样本外交易日 "+v.n+" 天，新象限与旧 GMM 的关联度 Cramér’s V 为 "+v.cramers_v+"。相邻有效交易日切换 "+v.switches+" 次，其中两轴同时切换 "+v.two_axis_switches+" 次。";
    const detail = document.getElementById("macro-validation-detail");
    detail.replaceChildren();
    for (const [year,shares] of Object.entries(v.annual_share)) {
      const line = document.createElement("p");
      line.textContent = year+" · "+data.labels.map(label=>label+" "+percent(shares[label]||0)).join(" / ")+" · 资料不足 "+percent(shares["资料不足"]||0);
      detail.append(line);
    }
    const differences = v.return_differences;
    const significant = differences.filter(r=>r.ci_bps[0]*r.ci_bps[1]>0).length;
    detail.append("标普、沪深300、黄金的次日收益共 "+differences.length+" 组两两比较，"+significant+" 组的 95% 分块区间未跨零（未校正多重比较）。");
    const news=data.event_study?.news;
    if(news) document.getElementById("news-study").textContent="新闻事件研究：在 "+news.sessions+" 个可评价交易日内，负面冲击提醒 "+news.signals+" 天，随后 10 个交易日内出现宏观象限切换 "+news.hits+" 天，命中率相对基准倍数 "+number(news.lift)+"。";
    table("macro-execution", e.comparison.filter(x=>x.bps===10).map(x=>[x.model,number(x.sharpe,3),number(x.annual_pct)+"%",number(x.drawdown_pct)+"%"]));
    document.getElementById("execution-period").textContent = e.start+" 至 "+e.end+" · "+e.n+" 个美股交易日。规则减 GMM 的超额夏普差，20 日配对块重采样 95% 区间 ["+ci.join(", ")+"]。";
    table("macro-alerts",e.alerts.map(x=>[x.signal,x.hits+" / "+x.days,percent(x.precision),number(x.lift),x.warned+" / "+x.events,number(x.median_lead,1)]));
    document.getElementById("alert-base").textContent="未来 20 个交易日标普收盘较信号日跌至少 3% 的基准率 "+percent(e.alerts[0].base_rate)+"。提前预警按回撤 5% 事件发生前 10 个交易日统计。";
    table("macro-groups",Object.entries(e.group_accuracy_drop_pp).sort((a,b)=>b[1]-a[1]).map(([group,drop])=>[group,number(drop)]));
  } catch (error) {
    card.textContent = "宏观数据暂不可用";
    document.getElementById("macro-axes").textContent = error.message;
  }
}


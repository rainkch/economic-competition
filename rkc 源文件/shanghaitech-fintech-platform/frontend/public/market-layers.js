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
    card.textContent = latest.label + (latest.boundary ? " · 接近分界" : "");
    document.getElementById("macro-date").textContent = data.as_of;
    document.getElementById("macro-axes").textContent =
      "工业产出近三个月平均环比 "+number(latest.ip_score)+"%（公布于 "+(latest.ip_released||"—")+"）；通胀动量 "+number(latest.cpi_score)+" 个百分点（公布于 "+(latest.cpi_released||"—")+"）。";
    document.getElementById("macro-risk").textContent = "VIX "+number(latest.vix)+" · 三年滚动分位 "+percent(latest.vix_percentile);
    document.getElementById("macro-term").textContent = "VIX / VIX3M − 1："+percent(latest.vix_term_slope)+"；9日 / 30日："+number(latest.vix9d_ratio)+"；20日已实现波动："+percent(latest.rv20)+"；隐含与历史方差差："+number(latest.vrp_proxy,4)+"。";
    document.getElementById("macro-cn").textContent = "中国 50ETF QVIX "+number(data.cn_last.cn_qvix_50etf)+"（"+data.cn_last.date+"，当日滚动分位 "+percent(data.cn_last.cn_qvix_percentile)+"）";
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


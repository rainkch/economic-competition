"""Submission chapters. Tables and charts are rendered from release metrics."""
from build_product_report import (page,grid,tile,shot,tbl,slab,panel,flow,fmt,graph,note,
    D,Q,MM,E,B,P,T,VER,JM,BT,WS,A,X,ROWS,SHELL,statistics,LOCAL_RUN)


def product():
    pages=[]
    add=pages.append
    summary=D["data"]["quality"]
    a=D["allocation"]
    baseline=D["benchmark_weights"]
    calendar=next(t for t in summary["timeliness_by_category"] if t["dataset_category"]=="calendar")
    full_alarm=Q["alert_validation"]["GMM避险"]
    oos_alarm=Q["alert_validation_oos"]["GMM避险"]
    q=Q["latest"]
    g=D["gmm"]
    model=D["multimodal_ablation"]
    add(page("概览","分布式金融市场状态监控平台",
        "面对同一天的两种市场判断，研究员如何选择配置、核查风险，并估算调仓成本？",
        grid(shot("cockpit","正式工作台 · 2026 年 4 月 30 日样本截面 · 本机模式","coverimg"),
             tile(f'{summary["accepted_business_rows"]:,}',"五类数据的业务记录","另有 40 行代码对照，隔离 1 行")+
             tile(f'{Q["rows"]:,}',"双模型共同覆盖的项目日","2005 年 1 月至 2026 年 4 月")+
             tile(f'{MM["signal_days"]:,}',"样本外逐日融合信号","自 2022 年 1 月起")+
             tile(f'{T["coverage"]:.2f}%',"Python 语句覆盖率",f'{T["passed"]} 项通过 · {T["skipped"]} 项限 Linux，已跳过'),
             cls="shotgrid"),
        f"上海科技大学首届金融科技竞赛　·　计算版本 {VER}　·　所有配置为历史研究示例",True))

    add(page("投研问题","同一天出现“过热”和 Risk-On，意味着什么",
        "宏观象限描述增长和通胀方向。GMM 根据跨资产价格识别交易环境。两个判断可以同时成立。",
        grid(panel("宏观象限　·　"+q["regime_label"],
            f'增长轴 {q["growth"]:+.2f}σ，通胀轴 {q["inflation"]:+.2f}σ。通胀尚未越过反向切换阈值，沿用上期方向。当前象限证据占比 {q["confidence"]*100:.1f}%。',"panel"),
             panel("跨资产画像　·　"+g["label"],
            f'当前平滑后验权重为 {g["confidence"]*100:.1f}%。该读数衡量价格特征与聚类的匹配程度，不能解释为未来上涨概率。',"panel"))+
        '<h2 class="mt">切换主模型后，目标配置怎样改变</h2>'+
        tbl(["资产","2×2 主导","GMM 主导","60 / 40 基准","切换后的变化"],
          [[k,f"{v:.1f}%",f'{a["gmm"][k]:.1f}%',f"{base:.0f}%",f'{a["gmm"][k]-v:+.1f} 个百分点']
           for k,v in a["2x2"].items() for base in [baseline[k]]],"num compact")+
        note(f'主模型占 78%，另一模型占 22%。五类数据融合风险分为 {MM["latest_ensemble_stress_prob_pct"]:.1f} 分，调整后再归一化。正式样本截至 {Q["end"]}。{Q["extended_as_of"]} 的延伸观察仅有部分输入，不用于替换正式结果。'),
        "依据　/　regimes/current、allocation-advice 与 verification.json 中的 allocation、quadrant"))

    add(page("系统架构","研究查询与实时消息分别经过哪些服务",
        "下图为 16 个服务的部署设计。初始化任务负责创建凭据、入库与建模。本机演示使用进程内调用，消息流与集群性能另行验证。",
        flow("批处理",("五类原始数据","原始 CSV、Excel、ZIP 只读挂载"),("init-data","校验、分块、隔离、训练、版本检查"),("分层仓库","SQLite 留存基准，按需镜像分发"))+
        flow("查询",("React 与 Nginx","3100 端口接收界面请求"),("只读网关","公开查询、GraphQL、版本化缓存"),("数据与特征服务","8001 查来源，8002 查模型与回测"))+
        flow("推送",("主网关与 Kafka","按标的和序列写入行情主题"),("Flink 作业","按键滚动计算，写入特征主题"),("主网关与 WebSocket","缓存特征，推送到已连接页面"))+
        flow("预警",("规则与异常判断","区分日频、逐笔和组合风险"),("预警服务　8003","保留事件、去重、确认和投递记录"),("处置工作台","按规则查看，外发需要单独配置"))+
        grid(slab("服务依赖","MySQL、ClickHouse、Redis、Kafka 和 MinIO 各自负责事务、序列、缓存、消息和对象。Flink 含作业管理、任务执行和提交三个服务。"),
             slab("启动边界","init-secrets 生成运行凭据。初始化通过后，前端才可连接工作服务。本机演示使用 SQLite 与进程内模块，完整分布式验收须单独执行。"),cls="mt"),
        "依据　/　docker-compose.yml · frontend/nginx.conf · pipeline/bootstrap.py · services/common/kafka_stream.py"))

    add(page("数据模型","业务实体如何关联到模型结果",
        "跨库关联通过业务键和日期完成。下图表示查询和计算关系，数据库只在本引擎内维护物理约束。",
        flow("资产",("dim_asset","MySQL · 39 项资产主数据"),("asset_code　1 对多","按资产代码和日期定位报价"),("dwd_asset_price","ClickHouse · 314,318 条价格"))+
        flow("特征",("meta_feature","MySQL · 23 项定义及版本"),("feature_code　1 对多","按代码连接定义与每日值"),("dws_daily_features","23 × 最近 1,500 个项目日"))+
        flow("状态",("ads_market_regime","按模型版本和日期保存 GMM"),("trade_date　按日对齐","同一版本内，每个日期对应两种判断"),("ads_quadrant_daily","6,552 日的象限、证据与轴值"))+
        flow("信号",("ads_fusion_signal","SQLite · 1,581 个风险分"),("trade_date　取交集","样本外才启用逐日融合回放"),("ads_model_diagnostics","按诊断名存储评估结果和版本"))+
        flow("预警",("alert_rule","规则、严重级别与启用状态"),("rule_code　1 对多","独立保留历史处置状态"),("alert_event","记录日期、事件详情与确认结果"))+
        note("研报元数据以 object_key 对应 MinIO 对象或本地镜像。新闻全文检索使用 SQLite FTS5。Redis 热特征按频率和资产代码分开存放。"),
        "依据　/　pipeline/database.py · infra/mysql/init.sql · infra/clickhouse/init.sql · services/common/storage_adapters.py"))

    add(page("数据质量",f'{summary["total_input_rows"]:,} 条输入如何核对',
        f'业务数据 {summary["accepted_business_rows"]:,} 条，代码对照 {summary["accepted_reference_rows"]:,} 条，隔离 {summary["total_quarantined_rows"]:,} 条。接收完整率衡量入库结果，数据时效另按实际可用日期核对。',
        tbl(["数据类别","业务记录","处理方式","页面中的核对位置"],[
            ["目标资产价格",f'{ROWS["dwd_asset_price"]:,}',"39 个资产，与代码对照分开统计","全球资产与多源数据 · 价格序列"],
            ["衍生指标",f'{ROWS["dwd_derived_indicator"]:,}',"31 组指标和期货成交额","衍生指标工作表"],
            ["宏观日历",f'{ROWS["dwd_macro_calendar"]:,}',f'{calendar["observed_rows"]:,} 条有实际值，{calendar["rows_without_value"]:,} 条无实际值',"历史截面 · 宏观事件"],
            ["新闻及社交文本",f'{sum(ROWS[x] for x in ("dwd_news_full","dwd_tech_full","dwd_wechat_articles")):,}',"新闻 900,703，科技 41,413，公众号 7,218","舆情检索与每日聚合"],
            ["机构研报",f'{ROWS["dwd_research_reports"]:,}',"按内容指纹校验本地镜像与原始归档","研报列表及原文"],
            ["业务合计",f'{summary["accepted_business_rows"]:,}',"另含代码对照后共接收 1,733,535 行","数据质量与血缘审计"],
        ],mark=[5])+
        grid(panel("文件数和审计项数",f'{summary["physical_files"]} 份原始文件对应 {summary["audit_items"]} 项指纹审计。两份 Excel 按 32 张工作表分别登记。接收完整率 {summary["overall_completeness_pct"]:.4f}%，异常新闻保留隔离原因与源行号。',"panel"),
             panel(f'数据时效达标 {summary["on_time_categories"]}/{summary["category_count"]} 类（{summary["overall_timeliness_pct"]:g}%）',f'日历排至 {calendar["scheduled_through"]}，有实际值的记录截至 {calendar["latest_date"]}。距考核日 {calendar["target_cutoff_date"]} 相差 {calendar["lag_days"]} 个自然日，超过 {summary["timeliness_tolerance_days"]} 日容差。',"panel"),cls="mt")+
        note(f'在副本移除 {calendar["rows_without_value"]:,} 条无实际值的日历记录后重算。两套状态、特征、情绪和融合信号五张表逐行一致，17 份诊断剔除耗时后相同。'),
        "依据　/　docs/DATA_QUALITY_REPORT.md · /api/v1/data/quality · evidence/calendar-comparison.json"))

    checks=[[r["event"],r["expected"],r["detected_regime"],"符合" if r["expected"]==r["detected_regime"] else "不符"] for r in D["events"]]
    add(page("特征与状态","从宏观变量与资产价格解释同一天的状态",
        f'按时间切分，训练期 {D["validation"]["train_samples"]:,} 日，样本外 {D["validation"]["test_samples"]:,} 日。状态解释和收益检验采用不同指标。',
        grid(panel("2×2　增长与通胀","对齐已公布的宏观变量与行情信号，计算增长、通胀两条轴。采用 ±0.5 的滞回区间，轴值在区间内时保留原方向。全期切换由 "+str(Q["without_hysteresis"]["switches"])+" 次降至 "+str(Q["switches"])+" 次。","panel"),
             panel("GMM　跨资产风险",f'从 23 项注册特征中选取 16 个核心输入。训练期的前六个主成分解释 {100*D["pca_variance"][-1]:.2f}% 方差。通过四状态高斯混合模型和单向平滑，识别市场内部的共同变化。',"panel"))+
        '<h2 class="mt">五个预选历史窗口中，有三个主导状态符合预设</h2>'+
        tbl(["预选窗口","预期状态","实际主导状态","结果"],checks,"compact",warn=[i for i,r in enumerate(checks) if r[3]=="不符"])+
        note(f'解释模型对 GMM 标签的训练期复现率为 {100*D["validation"]["surrogate_train_accuracy"]:.2f}%，样本外为 {100*D["validation"]["surrogate_test_accuracy"]:.2f}%。这衡量模型间的一致性。历史窗口事先选定，不能当作未来收益预测准确率。',True),
        "依据　/　pipeline/feature_regime.py · pipeline/quadrant_state.py · verification.json 中的 validation 和 events"))

    stages={r['code']:r for r in MM["ablation_full_oos"]}
    names=[("M1_PRICE","价格"),("EARLY_LR","特征直接拼接 · LR"),("EARLY_GBDT","特征直接拼接 · GBDT"),
           ("M1_M3_CAL","价格、衍生与日历"),("M4_OLD_1D","加入标题词频"),("M4_REGEX_6D","加入词袋正则"),
           ("M4_NEW_6D","加入结构化文本"),("M1_M5_FULL","再加入研报与科技文本")]
    rows=[]
    for k,s in names:
        r=stages[k]
        rows.append([s,f'{r["oos_auc"]:.4f}',fmt(r['top25_precision_pct']),f'{r["top25_lift"]:.3f}×'])
    def ci(pair,size=20):
        l,h=A["blocks"][str(size)][pair]["ci95"]
        return f"[{l:+.4f}, {h:+.4f}]"
    add(page("样本外检验","加入结构化文本后，样本外风险排序改善",
        f'{A["from"]} 至 {A["to"]} 共 {A["n"]:,} 个可评价日。中美权益每日等权组合在后续 20 个项目日内相对当日下跌至少 3.5% 记为正例，共 {A["positive"]} 日。',
        grid(tbl(["输入方案","AUC","高分组命中率","提升倍数"],rows,"num compact",mark=[6])+
          '<p class="mini sm">高分组取风险分位于最高四分之一的日期。提升倍数为该组命中率除以全部正例占比。</p>',
          slab("结构化文本对比前三类输入",f'AUC 变化 {A["blocks"]["20"]["text-structured"]["delta"]:+.4f}。20 日分块区间为 {ci("text-structured")}，60 日为 {ci("text-structured",60)}。')+
          slab("增加研报与科技文本后",f'五类对四类，差值 {A["blocks"]["20"]["full-text"]["delta"]:+.4f}，20 日区间 {ci("full-text")}。另将其余输入的权重比例固定，差值 {A["blocks"]["20"]["full-matched_no_m5"]["delta"]:+.4f}，区间 {ci("full-matched_no_m5")}。两者均跨零。')+
          slab("风险分怎样读",f'均值为 {MM["score_mean_pct"]:.2f} 分，事件发生率为 {MM["event_rate_pct"]:.2f}%。风险分用于排序，未做概率校准。'),cls="wide")+
        note(f'用同一批固定预测做配对循环分块抽样，每种块长重复 {A["trials"]:,} 次，列示 95% 百分位区间。差值使用未舍入的 AUC 计算。未重新拟合模型。'),
        "依据　/　multimodal_ablation · evidence/auc-paired.json · scripts/ablation_uncertainty.py"))

    add(page("收益核算","长假后的第一笔报价也需要计入收益",
        "2024 年 9 月 30 日和 10 月 8 日是沪深 300 的相邻有效报价。期间没有新价格，复市日需要保留完整涨跌幅。",
        grid(tile("4,017.8545","9 月 30 日收盘","前一次有效报价"),tile("4,256.0962","10 月 8 日收盘","节后首次报价"),tile("+5.9296%","复市日资产收益","旧口径误记为零"),cls="three")+
        '<h2 class="mt">把能否估值、能否调仓和能否形成特征分开判断</h2>'+
        tbl(["环节","当前口径","校验方法"],[
            ["持仓估值","沿用前次有效收盘，恢复报价时一次计入完整变化。","逐资产比对样本外所有相邻报价。"],
            ["调仓时点","五资产均有原始报价的工作日才调仓，当日收盘信号用于下一期。","保留休市持仓，记录权重自然变化。"],
            ["收益与费用","债券使用近似 8 年久期。单边换手为权重变化绝对值之和的一半。","策略与基准都扣成本，比较 0、10、50 bp。"],
            ["年化与回撤","净值按实际日历跨度年化。波动率按每年观测频率折算。","计算回撤时包含起始净值 1。"],
            ["特征有效性","特征填充保留时效限制，估值沿用不构成新的可交易报价。","识别无报价日期，单独展示真实报价日。"],
        ],"compact")+
        note("原抽查中的 18 笔漏计包括沪深 300 的 9 笔变动和中债 10 年期代理的 9 笔变动。周末日期仍属于项目时间轴，因此 20 个项目日不保证包含 20 次成交机会。"),
        "依据　/　pipeline/portfolio.py · tests/test_portfolio_regression.py · 样本外区间为 2022-01-01 至 2026-04-30"))

    rows=[]
    for label,key in [("2×2 默认固定配置","2x2/fixed"),("2×2 首页权重情景","2x2/homepage_fixed"),
                      ("2×2 逐日融合","2x2/dynamic"),("GMM 默认固定配置","gmm/fixed"),
                      ("GMM 逐日融合","gmm/dynamic"),("60 / 40 基准","bench")]:
        r=B[key+"/10"]["oos_strategy_metrics"] if key!="bench" else B["2x2/dynamic/10"]["oos_benchmark_metrics"]
        rows.append([label,*[fmt(r[col]) for col in ("ann_return_pct","ann_vol_pct","max_drawdown_pct")],
                     f'{r["return_vol_ratio"]:.3f}',f'{r["terminal_nav"]:.4f}'])
    add(page("配置对照","固定权重情景和逐日回放回答不同问题",
        "样本外共 1,581 个项目日，单边交易成本 10 bp。表内收益已扣成本。收益波动比使用几何年化净收益除以年化波动。",
        tbl(["配置方式","年化净收益","年化波动","最大回撤","收益波动比","期末净值"],rows,"num compact",mark=[2])+
        grid(panel("首页的固定权重试算","只替换当前状态对应的一行权重。历史上每次再次出现该状态，都使用同一组假设。这个结果属于情景分析，不能当作历史当天已经生成了今天的配置。","panel"),
             panel("首页的动态回放","按各日的两套状态和当时可得的风险分更新配置。起点使用 60 / 40 组合，之后仅在合格报价日调仓。历史固定表从全期起跑，样本外截取时保留此前持仓。","panel"),cls="mt")+
        note(f'另一个指标是扣息超额夏普。2×2 默认固定配置的样本外值为 {Q["backtest"]["oos_strategy"]["excess_sharpe"]:.3f}，基准为 {Q["backtest"]["oos_benchmark"]["excess_sharpe"]:.3f}。使用美国三个月国债收益率作为现金利率代理。'),
        "依据　/　verification.json 中的 backtests · POST /api/v1/regimes/backtest-custom · 历史结果不代表未来表现"))

    dy=B["2x2/dynamic/10"]
    add(page("成本敏感性","交易成本上升时，逐日融合的收益会下降",
        f'共 {dy["joint_signal_days"]:,} 个合格信号日，执行 {dy["rebalances"]:,} 次再平衡，2×2 逐日融合的年均单边换手约为 {dy["annual_turnover"]:.2f} 倍。下图为单边 10 bp 的样本外净值。',
        graph([x[:7] for x in dy["dates"]],[dy["strategy_nav"],dy["benchmark_nav"]],["2×2 逐日融合","60 / 40 基准"],low=.75,high=1.45,height=235)+
        '<p class="mini sm">按周五及样本末日抽点展示。净值、回撤和波动均按完整项目日序列计算。</p>'+
        '<h2 class="mt">只调整单边费率，比较年化净收益</h2>'+
        tbl(["样本外","0 bp","10 bp","50 bp","从 10 提到 50 bp"],
          [[label,*[fmt(B[f"{key}/{fee}"]["oos_strategy_metrics"]["ann_return_pct"]) for fee in (0,10,50)],
            f'{B[key+"/50"]["oos_strategy_metrics"]["ann_return_pct"]-B[key+"/10"]["oos_strategy_metrics"]["ann_return_pct"]:+.2f} 个百分点']
           for key,label in [("2x2/fixed","2×2 默认固定配置"),("2x2/dynamic","2×2 逐日融合"),("gmm/dynamic","GMM 逐日融合")]],"num compact",mark=[1])+
        note("费率敏感性反映换手成本。模拟没有覆盖实际买卖价差、冲击成本、跨市场结算和全部汇率风险。"),
        "依据　/　verification.json 中的 2x2/dynamic 与 gmm/dynamic · 1 bp 等于 0.01 个百分点"))

    alerts=[]
    for sr,field in [("全期","alert_validation"),("样本外","alert_validation_oos")]:
        for code in ("滞胀","GMM避险"):
            r=Q[field][code]
            alerts.append([sr,code,f'{r["hits"]} / {r["triggers"]}',fmt(r['precision']*100),
                fmt(r['base_rate']*100),str(r["signal_runs"]),f'{r["run_hits"]} / {r["signal_runs"]}',f'{r["early_warnings"]} / {r["episodes"]}'])
    add(page("预警评价","样本外只有两段 GMM 避险信号",
        "沪深 300 与标普 500 在全样本起点等额买入并持有。组合在未来 20 个项目日内相对触发日跌幅达到 3%，才记当天命中。",
        tbl(["范围","状态","命中日 / 触发日","命中率","同期基准","连续段","首日命中","提前覆盖"],alerts,"num compact",warn=[2,3])+
        f'<p class="mini sm">全期从 {full_alarm["start"]} 起，{full_alarm["base_hits"]:,} / {full_alarm["eligible"]:,} 日达到阈值。样本外从 {oos_alarm["start"]} 起，{oos_alarm["base_hits"]:,} / {oos_alarm["eligible"]:,} 日达到阈值。均只评价至 {oos_alarm["last_evaluable"]}。</p>'+
        grid(panel("按段看，避免重复计数","连续多日出现同一状态合并为一段。只检查首日，可减少重复统计。相邻段的后续窗口仍可能重叠，段数不能视作相互独立的样本量。","panel"),
             panel("怎样衡量提前覆盖","回看 20 个项目日，首次出现 5% 回撤记为事件，间隔须超过 20 日。再看事件前 10 日有无预警。样本外有 10 次事件。","panel"),cls="mt")+
        note("两个样本外状态的逐日命中率都低于同期基准。风险状态用于提示复核，当前数据不足以证明稳定的提前预警能力。此处 3% 的状态检验与前文 3.5% 的融合标签分别计算。",True),
        "依据　/　pipeline/alert_evidence.py · verification.json 中的 alert_validation 和 alert_validation_oos"))

    add(page("历史复核","先看当日依据，再单独打开事后验证",
        "先看 2025 年 4 月 11 日的宏观过热与 GMM 避险，再用 2024 年 4 月 2 日的滞胀做对照。两个窗口只用于说明检验方法。",
        grid(shot("history","历史截面还原 · 选择 2025-04-11 后主动点击事后验证"),
             slab("一次未命中",f'截至 {E["2025-04-11"]["end_date"]}，最低点为 {E["2025-04-11"]["low_date"]}，相对起点为 {E["2025-04-11"]["min_return_pct"]:.4f}%，没有达到阈值。')+
             slab("一次命中",f'2024-04-02 出现滞胀。4 月 19 日的相对收益为 {E["2024-04-02"]["min_return_pct"]:.4f}%，刚好越过阈值。先按原值判断，再展示小数。')+
             slab("两类不能评价的日期","样本末日缺少未来窗口，结果显示不可评价。12 月的预警超出样本，回看时会同时注明原始预警日期和可用的模型截止日。"),cls="shotgrid")+
        note("历史截面按记录中可得的日期对齐，不能替代完整的宏观数据历次修订档案。未来窗口只在主动点击后加载。"),
        "依据　/　scripts/verify_shell.py · docs/screenshots/history_hit.png 和 date_alignment.png"))

    add(page("工程与治理","一次状态查询，怎样追到特征和原始来源",
        "从总览进入数据、模型和特征分析，再核对告警和数据质量。对外演示使用访客只读权限。",
        grid(shot("governance","数据质量与血缘审计 · 业务入库数、隔离数和来源覆盖"),
             slab("数据与特征","在全球资产页切换品种、查看异动日期。在跨资产因子页比较不同状态的相关性，核对窗口、特征代码与计算口径。")+
             slab("预警与处置","查看触发条件和历史事件。写入需要鉴权。重试外发与确认处置分别留痕，现场演示不向外部群组发消息。")+
             slab("运行与审计","质量页提供监控入口。检查版本、延迟、错误和缓存回退。界面提示快照回退时，先确认采集时间和服务健康。"),cls="shotgrid")+
        note("版本升级在事务中更新派生结果。对照原库核验用户、规则、预警、投递记录及资产价格等保留表。本机与独立重建库的核心模型输出已对照。"),
        "依据　/　pipeline/model_upgrade.py · scripts/verify_ui.py · services/api_gateway/main.py · docs/ADR.md"))

    add(page("产品设计","六个页面如何支持一次配置复核",
        "研究员从配置差异追溯证据，风控人员核对预警是否有效，运维人员核实运行版本。三个角色使用同一组日期和来源标识。",
        tbl(["入口","要回答的业务问题","可执行的操作","容易误读的地方"],[
            ["01　宏观与配置总览","为何改变资产比例","切换主模型，比较目标与基准","证据度和后验权重不代表涨跌概率。"],
            ["02　全球资产与多源数据","当日有哪些可用信息","检索价格、日历、新闻和研报","各源更新日期不同。"],
            ["03　状态推演与组合沙盒","成本如何影响结果","固定试算、逐日回放、调整费率","今日配置回填是情景假设。"],
            ["04　跨资产因子与相关性","联动关系是否改变","查看热力图、驱动因子与历史区间","相关性不能识别因果。"],
            ["05　实时盘口与风险预警","哪些信号需要复核","点事件日期回看，查看分期命中率","外部行情不可用时辨认本地日线。"],
            ["06　数据质量与血缘审计","当前结果来自哪个仓库","核对隔离、血缘、监控和模型版本","单一网关无法代表整个集群。"],
        ],"compact")+
        grid(panel("跨页操作","顶栏模型选择同步到工作台，离开并返回仍保留选择。历史侧栏单独接受日期，事后结果按需查看，避免把未来信息混在当日判断中。","panel"),
             panel("可见权限","默认访客用于公开看板。查看隔离明细需要相应角色，规则写入和预警确认要求管理员鉴权。演示期间不录入发信目标。","panel"),cls="mt"),
        "产品验收　/　scripts/verify_ui.py · scripts/verify_shell.py · evidence/20261227-local/ui-check.json"))

    add(page("技术选型","按访问方式选择存储和查询键",
        "区间聚合、对象读取和事务处置需要不同的数据组织方式。通过资产、特征、规则及日期等业务键保持可追溯性。",
        tbl(["组件","主要请求","组织与索引","需要承担的代价"],[
            ["MySQL","规则和账户的唯一识别","资产、特征、规则、用户名唯一键","维护事务记录与分析副本的一致性。"],
            ["ClickHouse","按品种查一段价格","月分区，按资产代码和日期排序","跨全市场查单日需另一种访问路径。"],
            ["ClickHouse","查询特征与状态轨迹","特征代码或模型版本在前，日期在后","月度分区和重算替换要协调。"],
            ["SQLite / FTS5","全文检索与本机复核","正文倒排，来源和发布日期复合索引","单机并发写入能力有限。"],
            ["MinIO","按对象键取研报","元数据留表内，原文单独存档","需要同步校验对象和元数据。"],
            ["Redis","查询最新流特征","按资产和频率区分，设置有效期","缓存过期必须重建，不能充当档案。"],
        ],"compact")+
        grid(panel("实时链路","Kafka 解耦接入与计算，Flink 按键保留窗口状态。检查点保护作业状态，写回 Kafka 使用至少一次语义。事件消费端仍需按标识去重。","panel"),
             panel("接口层","REST 提供固定查询、状态和导出。GraphQL 聚合只读字段。WebSocket 承担推送。读池与主网关分工，避免对失败写入盲目重试。","panel"),cls="mt"),
        "技术依据　/　infra/mysql/init.sql · infra/clickhouse/init.sql · pipeline/database.py · docs/ADR.md"))

    ext=X
    def ext_ci(span):
        low,high=ext["blocks"][str(span)]["external-price"]["ci95"]
        return f"[{low:+.4f}, {high:+.4f}]"
    erows=[]
    for yr,val in ext["years"].items():
        control,other=val["auc"]["price"],val["auc"]["external"]
        erows.append([yr if yr!="2026" else "2026 至 4 月 10 日",val["n"],val["positive"],f"{control:.4f}",f"{other:.4f}",f"{other-control:+.4f}"])
    erows.append(["全部样本外日期",ext["n"],ext["positive"],f'{ext["auc"]["price"]:.4f}',f'{ext["auc"]["external"]:.4f}',f'{ext["blocks"]["20"]["external-price"]["delta"]:+.4f}'])
    add(page("外部数据检验","加入隐含波动率后，整体风险排序没有改善",
        "沿用 17 项价格基线及 3.5% 标签。一次加入 VIX、VIX 与三个月期限的比值、九天与 VIX 的比值和 50ETF QVIX。正式模型保持不变。",
        tbl(["可评价日","日期数","正例","价格 AUC","加入外部变量","AUC 增量"],erows,"num compact",warn=[5])+
        grid(panel("按评价日可用数据对齐",f'使用评价日前 1 至 5 个自然日的最近收盘。缺值按当轮训练均值处理。四项同时覆盖 {ext["complete_external_days"]:,} 日。两组每 40 个项目日扩窗重训。' ,"panel"),
             panel("检验增量的不确定性",f'固定预测配对分块抽样 {ext["trials"]:,} 次，20 日和 60 日的 95% 区间分别为 {ext_ci(20)} 和 {ext_ci(60)}。年度增量按未舍入的 AUC 计算。' ,"panel"),cls="mt")+
        note("隐含波动率可用于跨市场监控。这组对照尚未证明对风险排序有显著增益。以上结果只对应本次选取的四项变量和建模方法。",True),
        "补充实验　/　scripts/external_evidence.py · docs/EXTERNAL_DATA_VALIDATION.md · evidence/external-volatility.json"))

    add(page("复现与审查","从原始文件到可验收的结果",
        "每次修正先复现旧结果，再用独立数据和可执行检查核对。AI 辅助生成和检查代码，团队仍需能解释关键假设与限制。",
        flow("源文件",("47 份物理文件","重新计算原始文件 SHA-256"),("77 项审计","工作表与 ZIP 内容对应物理文件"),("核对记录","77 项均与本机仓库匹配"))+
        flow("仓库",("独立重建","在空库中导入五类原始数据"),("比对后升级","核对输入，事务发布派生结果"),("版本检查","模型、状态、信号末日一致"))+
        flow("产品",("回归测试","检查计算公式、权限和降级"),("浏览器演练","检查六页及两模型共 40 个权重"),("结果归档","页面、原始压测、JSON 和文档"))+
        grid(panel("需要团队解释的金融取舍","为什么用共同报价日调仓、如何估算债券久期、两套标签有何不同、为什么不能用全期预警结果替代样本外表现。","panel"),
             panel("需要团队解释的工程取舍","为什么拆分读写与消息链路、如何识别旧卷、如何在上游超时时提示降级，以及如何在隔离环境重跑压力和权限测试。","panel"),cls="mt")+
        note("本轮未将竞赛原始文件、运行凭据或用户配置纳入源码交付包。完整复现实验需按 README 单独放置授权数据。"),
        "复现指南　/　README.md · docs/AI_COLLABORATION_LOG.md · scripts/verify_submission.py"))

    std=JM["standard"]["all"]
    bu=LOCAL_RUN
    add(page("验证与交付","哪些结论已验证，哪些还要在集群上复测",
        "本机使用 Windows、SQLite 和单进程网关。修订后复测了同步突发、首屏与自动化用例。JMeter 和推送引用同日早先的实测。",
        tbl(["项目","负载或样本","实测结果","验证范围"],[
            ["分散访问¹",f'JMeter · {std["active"]} 用户 · {std["requests"]:,} 请求',f'P95 为 {std["p95"]} ms，{JM["standard"]["rps"]:.2f} 次/秒',f'失败 {std["failed"]}，{std["requests"]-std["under_50"]} 次用时 ≥ 50 ms'],
            ["同步突发","120 用户 · 每轮 3,000 请求",f'五轮 P95 中位数 {bu["median"]:.2f} ms',f'{bu["passed"]} / 5 轮 P95 低于 50 ms'],
            ["实时推送¹","一次连接 · 300 次顺序发送",f'P95 为 {WS["p95_ms"]:.2f} ms',"本机 HTTP 至 WebSocket"],
            ["首屏可读","正式界面 · 5 个新浏览器上下文",f'中位数 {bu["first_median"]:.1f} ms',"状态及权重可见，未等全部图表"],
            ["自动化测试","Python · pipeline、services、flink_jobs",f'{T["passed"]} 通过，{T["skipped"]} 跳过，覆盖 {T["coverage"]:.2f}%',"Linux 特有用例需换环境执行"],
            ["分布式吞吐","12 月 25 日旧版记录","合成消息最低 141,380 条/秒","新版本集群仍需复测"],
        ],"compact",warn=[5])+
        grid(panel("本机复核入口","在项目目录运行 start-local.cmd，核对模型版本、末日与信号数。主报告配套证据、优化前后数据及监控原图见加分材料。","panel"),
             panel("提交前的独立验收","已解析 Compose 配置。此次未运行 Docker 引擎。集群复验需要独立新卷，并覆盖旧卷兼容性、故障恢复与连续流吞吐。","panel"),cls="mt")+
        note("¹ 两项为本机早先记录。各轮 P95 的中位数与合并所有请求得到的 P95 含义不同。全部配置仅供历史研究。",True),
        "依据　/　docs/verification.json · evidence/20261227-local · 加分报告第 2、3、5、9、10 页"))
    return pages
